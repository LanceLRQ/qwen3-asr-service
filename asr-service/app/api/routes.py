import asyncio
import os
import uuid
import hmac
import logging
import queue
from datetime import datetime
from operator import itemgetter
from threading import Event
from typing import Literal
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from app.api.schemas import (
    ASRResponse, TaskStatusResponse, TaskListResponse, CancelResponse, ServicePolicy,
)
from app.config import UPLOADS_DIR, MAX_AUDIO_FILE_SIZE
from app.engines.remote_asr_engine import RemoteASRError
from app.runtime.offline import OfflineBusy
from app.runtime.task_store import HistoryUnavailable
from app.utils.validation import normalize_request
import app.config as cfg

logger = logging.getLogger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)


def api_key_matches(credentials: HTTPAuthorizationCredentials | None) -> bool:
    """Bearer 凭证是否匹配 cfg.API_KEY；未配置 API_KEY 时恒 True（放行）。

    单一鉴权谓词：兼容层 verify_openai_key/verify_dashscope_key 共用，仅错误信封各异。
    """
    if not cfg.API_KEY:
        return True
    return credentials is not None and hmac.compare_digest(
        credentials.credentials, cfg.API_KEY)


async def verify_api_key(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
):
    """配置了 API_KEY 时，要求请求携带有效的 Bearer token"""
    if not api_key_matches(credentials):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing API key",
        )


# 支持的音频文件扩展名
ALLOWED_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".wma", ".amr", ".opus"}

# 流式写入磁盘的分块大小
UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1MB

# 运行时依赖，由 main.py 启动时注入
_task_manager = None
_task_store = None
_tagger = None
_scene_map = None
_runner = None
_capabilities = {}


def init_routes(task_manager, task_store=None, tagger=None, scene_map=None, runner=None, *, capabilities=None):
    """注入运行时依赖（task_store/tagger 可选：未启用时为 None，对应端点 503/读路径不变）"""
    global _task_manager, _task_store, _tagger, _scene_map, _runner, _capabilities
    _task_manager = task_manager
    _task_store = task_store
    _tagger = tagger
    _scene_map = scene_map
    _runner = runner
    _capabilities = capabilities or {}


async def _save_upload(file: UploadFile) -> tuple[str, str]:
    """校验扩展名 + 流式落盘（边写边查大小上限）。返回 (save_path, file_ext)。"""
    file_ext = os.path.splitext(file.filename or "audio.wav")[1].lower() or ".wav"
    if file_ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的音频格式 '{file_ext}'，支持：{', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )
    os.makedirs(UPLOADS_DIR, exist_ok=True)
    save_path = os.path.join(UPLOADS_DIR, f"{uuid.uuid4()}{file_ext}")
    max_bytes = MAX_AUDIO_FILE_SIZE * 1024 * 1024
    total_size = 0
    try:
        with open(save_path, "wb") as f:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"文件过大（>{MAX_AUDIO_FILE_SIZE}MB），最大支持 {MAX_AUDIO_FILE_SIZE}MB",
                    )
                f.write(chunk)
    except BaseException:
        if os.path.exists(save_path):
            os.remove(save_path)
        raise
    return save_path, file_ext


# ─── 离线批处理控制器（纯函数，v1/v2 共用同一组实现）───

async def _asr_form(
    language: str | None = Form(None),
    identify_speakers: bool = Form(False),
    return_speaker_id: bool = Form(False),
    with_punc: bool | None = Form(None),
    with_words: bool | None = Form(None),
    diarize: bool | None = Form(None),
    max_segment: int | None = Form(None),
    speaker_id_threshold: float | None = Form(None),
    speaker_id_margin: float | None = Form(None),
    scene_preset: str | None = Form(None),
    context: str | None = Form(None),
    hotwords: list[str] | None = Form(None),
    with_itn: bool = Form(False),
) -> dict:
    try:
        return normalize_request(
            language=language, identify_speakers=identify_speakers,
            return_speaker_id=return_speaker_id, with_punc=with_punc, with_words=with_words,
            diarize=diarize, max_segment=max_segment, speaker_id_threshold=speaker_id_threshold,
            speaker_id_margin=speaker_id_margin, scene_preset=scene_preset,
            context=context, hotwords=hotwords, with_itn=with_itn)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


async def submit_asr(
    file: UploadFile = File(...),
    params: dict = Depends(_asr_form),
) -> ASRResponse:
    """提交 ASR 任务。

    可选按请求覆盖（缺省=服务端默认）：with_punc/with_words/diarize 降级开关、
    max_segment 分段时长、speaker_id_threshold/margin 声纹识别严格度。功能未启用的
    覆盖项不报错，转写结果的 result.warnings 列出被忽略项。
    """
    if _task_manager is None:
        raise HTTPException(status_code=503, detail="服务尚未就绪，请稍后重试")

    save_path, _ = await _save_upload(file)
    try:
        task_id = _task_manager.submit(
            file_path=save_path, owns_file=True, wav_name=file.filename, **params)
    except queue.Full:
        os.remove(save_path)
        raise HTTPException(status_code=503, detail="任务队列已满，请稍后重试")

    return ASRResponse(task_id=task_id)


async def sync_asr(
    request: Request,
    file: UploadFile = File(...),
    params: dict = Depends(_asr_form),
) -> dict:
    """直接返回与任务 result 同形的离线结果，不入队、不写任务记录。"""
    runner = _runner
    if runner is None:
        raise HTTPException(status_code=503, detail="服务尚未就绪，请稍后重试")
    save_path, _ = await _save_upload(file)
    cancelled = Event()

    def work():
        try:
            if not cancelled.is_set():
                return runner.direct(save_path, **params, cancelled=cancelled.is_set)
        finally:
            # 超时或断连后推理可能仍在读文件，清理也由工作线程负责。
            os.remove(save_path)

    # 默认线程池可能正在等待其他任务，先快速拒绝，direct 仍在执行时原子准入。
    try:
        if runner.busy:
            raise HTTPException(status_code=503, detail="转写服务繁忙，请稍后重试")
        if await request.is_disconnected():
            raise HTTPException(status_code=499, detail="客户端已断开连接")
        future = asyncio.get_running_loop().run_in_executor(None, work)
    except BaseException:
        os.remove(save_path)
        raise

    # 上传已读完，下一条 ASGI 入站消息即断连。自提交工作线程起计时。
    disconnect = asyncio.create_task(request.receive())
    try:
        done, _ = await asyncio.wait(
            (future, disconnect), timeout=cfg.SYNC_TIMEOUT, return_when=asyncio.FIRST_COMPLETED)
        if future not in done:
            if disconnect in done:
                raise HTTPException(status_code=499, detail="客户端已断开连接")
            raise HTTPException(status_code=504, detail="同步转写等待超时")
        try:
            return future.result()
        except OfflineBusy:
            raise HTTPException(status_code=503, detail="转写服务繁忙，请稍后重试")
        except RemoteASRError:
            raise HTTPException(status_code=502, detail="远端转写服务请求失败")
        except ValueError:
            raise HTTPException(status_code=400, detail="音频格式或时长不符合要求")
        except Exception as exc:
            logger.error("同步转写失败（%s）", type(exc).__name__)
            raise HTTPException(status_code=500, detail="同步转写失败")
    finally:
        disconnect.cancel()
        if not future.done():
            cancelled.set()
            # 保留线程任务，取走迟到的异常，避免取消尚未启动的文件清理。
            future.add_done_callback(lambda f: None if f.cancelled() else f.exception())
        await asyncio.gather(disconnect, return_exceptions=True)


async def tag_audio(
    file: UploadFile = File(...),
    with_scene: bool = Form(True),
    scene_preset: str | None = Form(None),
) -> dict:
    """只打标不转写：解码音频 → 通用音频事件标注（audio_events 事件段）+ 可选 scene 时间线。

    同步返回（解码 + 推理在线程内执行，不阻塞事件循环）。未启用音频标注时 503。
    scene_preset 可按请求覆盖场景判定预设（缺省=服务端生效权重）。
    """
    if _tagger is None:
        raise HTTPException(
            status_code=503, detail="音频标注未启用（需以 --enable-audio-tagging 启动）")

    save_path, _ = await _save_upload(file)

    def _work():
        import soundfile as sf
        from app.pipeline.audio_preprocessor import convert_to_wav
        from app.runtime import audio_tagging, scene_mapper
        if scene_preset:
            _p = scene_mapper.resolve_preset(scene_preset)
            vocal_priority, singing_min, singing_bias = (
                _p["vocal_priority"], _p["singing_min"], _p["singing_bias"])
        else:
            vocal_priority = cfg.SCENE_VOCAL_PRIORITY
            singing_min = cfg.SCENE_SINGING_MIN
            singing_bias = cfg.SCENE_SINGING_BIAS
        wav_path = save_path + ".16k.wav"
        try:
            convert_to_wav(save_path, wav_path)
            wav, sr = sf.read(wav_path, dtype="float32")
            return audio_tagging.tag_wav(
                _tagger, wav, sr,
                interval_ms=cfg.AUDIO_TAGGING_INTERVAL_MS, topk=cfg.AUDIO_TAGGING_TOPK,
                scene_enable=with_scene, scene_map=_scene_map,
                silence_dbfs=cfg.SCENE_SILENCE_DBFS, vocal_priority=vocal_priority,
                singing_min=singing_min, singing_bias=singing_bias,
                weights=cfg.SCENE_WEIGHTS or None)
        finally:
            for p in (save_path, wav_path):
                if os.path.exists(p):
                    os.remove(p)

    try:
        return await asyncio.to_thread(_work)
    except Exception as e:
        logger.error(f"音频打标失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="音频打标失败")


async def get_policy() -> ServicePolicy:
    """仅列出实际装配的策略。未装配对应声纹能力时不推测其配置。"""
    if _task_manager is None:
        raise HTTPException(status_code=503, detail="服务尚未就绪，请稍后重试")
    offline = _capabilities.get("speaker_identification")
    stream = _capabilities.get("stream", {}).get("speaker_identification")
    return ServicePolicy(
        task_persistence=_task_store is not None,
        task_retention_days=max(0, _task_store.retention_days) if _task_store is not None else None,
        task_result_ttl_seconds=cfg.TASK_RESULT_TTL,
        task_cleanup_interval_seconds=cfg.TASK_CLEANUP_INTERVAL,
        max_upload_bytes=MAX_AUDIO_FILE_SIZE * 1024 * 1024,
        speaker_auto_enroll=cfg.SPEAKER_AUTO_ENROLL if offline else None,
        stream_speaker_auto_enroll=cfg.STREAM_SPEAKER_AUTO_ENROLL if stream else None,
        speaker_store_audio=cfg.SPEAKER_STORE_AUDIO if offline else None,
    )


async def list_tasks(
    status: str | None = None,
    history: bool = False,
    limit: int = 50,
) -> TaskListResponse:
    """获取任务列表，可通过 status 参数筛选（pending/processing/completed/failed/cancelled）。

    history=true 且任务持久化开启时，合并库内历史任务（task_id 去重内存优先，
    created_at 倒序，截断 limit 条）。
    """
    if _task_manager is None:
        raise HTTPException(status_code=503, detail="服务尚未就绪，请稍后重试")

    tasks = _task_manager.list_tasks(status=status)
    if history and _task_store is not None:
        seen = {t["task_id"] for t in tasks}
        rows = await asyncio.to_thread(_task_store.list_history, limit, status)
        tasks.extend(r for r in rows if r["task_id"] not in seen)
        tasks.sort(key=lambda t: t.get("created_at") or "", reverse=True)
        tasks = tasks[:limit]
    return TaskListResponse(total=len(tasks), tasks=tasks)


async def _history_call(operation, *args, **kwargs):
    try:
        return await asyncio.to_thread(operation, *args, **kwargs)
    except HistoryUnavailable as exc:
        logger.warning("任务历史暂不可用", exc_info=True)
        raise HTTPException(status_code=503, detail="任务历史暂不可用，请稍后重试") from exc


async def list_tasks_v2(
    status: str | None = None,
    history: bool = False,
    limit: int = 50,
    paged: bool = False,
    cursor: str | None = None,
    filename: str | None = None,
) -> TaskListResponse:
    """显式分页时按 (created_at, task_id) 倒序。total 仍为本次返回条数。"""
    if not paged and cursor is None and filename is None:
        return await list_tasks(status, history, limit)
    if _task_manager is None:
        raise HTTPException(status_code=503, detail="服务尚未就绪，请稍后重试")
    if not 1 <= limit <= 500:
        raise HTTPException(status_code=422, detail="分页 limit 必须在 1 到 500 之间")
    before = None
    if cursor is not None:
        created_at, _, task_id = cursor.partition("|")
        try:
            datetime.fromisoformat(created_at)
        except ValueError:
            raise HTTPException(status_code=422, detail="无效的任务游标")
        if not task_id or "|" in task_id:
            raise HTTPException(status_code=422, detail="无效的任务游标")
        before = (created_at, task_id)

    # 先取全部内存 ID，再筛选。否则库内旧状态或文件名可能让已排除的任务重新出现。
    memory = _task_manager.list_tasks()
    key = itemgetter("created_at", "task_id")
    needle = (filename or "").casefold()
    tasks = [
        dict(task, can_delete=False) for task in memory
        if (not status or task["status"] == status)
        and (not needle or needle in (task.get("wav_name") or "").casefold())
        and (before is None or key(task) < before)
    ]
    if history and _task_store is not None:
        rows = await _history_call(
            _task_store.list_history, limit + 1, status, before=before, filename=filename,
            exclude={task["task_id"] for task in memory})
        tasks.extend(dict(row, can_delete=True) for row in rows)
    tasks.sort(key=key, reverse=True)
    page = tasks[:limit]
    next_cursor = "|".join(key(page[-1])) if len(tasks) > limit else None
    return TaskListResponse(total=len(page), tasks=page, next_cursor=next_cursor)


async def get_task_detail(task_id: str) -> TaskStatusResponse:
    """查询单个任务详情（含识别结果）。内存未命中时查持久化库（历史任务兜底）。"""
    return await _task_detail(task_id, strict=False)


async def get_task_detail_v2(task_id: str) -> TaskStatusResponse:
    """查询单个任务详情（含识别结果）。历史库暂时不可用时返回 503，可按原编号重试。"""
    return await _task_detail(task_id, strict=True)


async def _task_detail(task_id: str, *, strict: bool) -> TaskStatusResponse:
    if _task_manager is None:
        raise HTTPException(status_code=503, detail="服务尚未就绪，请稍后重试")

    task = _task_manager.get_task(task_id)
    if not task and _task_store is not None:
        if strict:
            task = await _history_call(_task_store.get_task, task_id, strict=True)
        else:
            task = await asyncio.to_thread(_task_store.get_task, task_id)
    if not task:
        return TaskStatusResponse(
            task_id=task_id,
            status="not_found",
            progress=0.0,
        )

    return TaskStatusResponse(
        task_id=task["task_id"],
        status=task["status"],
        progress=task["progress"],
        result=task.get("result"),
        error=task.get("error"),
        wav_name=task.get("wav_name"),
        created_at=task.get("created_at"),
        finished_at=task.get("finished_at"),
    )


async def get_task_status(task_id: str) -> TaskStatusResponse:
    """查询任务状态（已过时，请使用 GET /tasks/{task_id}）"""
    return await get_task_detail(task_id)


async def cancel_asr(task_id: str) -> CancelResponse:
    """取消 ASR 任务；对仅存在于持久化库的历史（终态）任务 = 删除记录"""
    return await cancel_asr_v2(task_id)


async def cancel_asr_v2(
    task_id: str, intent: Literal["cancel", "delete"] | None = None,
) -> CancelResponse:
    """显式取消绝不删除历史，显式删除绝不取消活动任务。省略意图保留旧行为。"""
    if _task_manager is None:
        raise HTTPException(status_code=503, detail="服务尚未就绪，请稍后重试")

    if intent == "delete":
        result = await _history_call(_task_manager.delete_history, task_id)
        if result == "conflict":
            raise HTTPException(status_code=409, detail="仅可删除已归档的终态任务")
        return CancelResponse(task_id=task_id, status=result,
                              message="历史任务记录已删除" if result == "deleted" else "任务不存在")

    previous_status = await asyncio.to_thread(_task_manager.cancel_task, task_id)
    if previous_status is None and intent == "cancel" and _task_store is not None:
        previous_status = await _history_call(_task_store.get_status, task_id)
        if previous_status in ("pending", "processing"):
            raise HTTPException(status_code=409, detail="任务不在当前服务队列中")

    if previous_status is None:
        if intent is None and _task_store is not None and await asyncio.to_thread(_task_store.delete_task, task_id):
            return CancelResponse(
                task_id=task_id,
                status="deleted",
                message="历史任务记录已删除",
            )
        return CancelResponse(
            task_id=task_id,
            status="not_found",
            message="任务不存在",
        )

    if previous_status == "pending":
        return CancelResponse(
            task_id=task_id,
            status="cancelled",
            message="任务已取消",
        )

    if previous_status == "processing":
        return CancelResponse(
            task_id=task_id,
            status="cancelled",
            message="已发送取消请求，任务将在当前 chunk 处理完成后停止",
        )

    return CancelResponse(
        task_id=task_id,
        status=f"already_{previous_status}",
        message=f"任务已处于 {previous_status} 状态，无法取消",
    )


def build_offline_router(prefix: str, *, include_deprecated: bool = False) -> APIRouter:
    """离线批处理路由工厂；v2 扩展历史查询、操作意图与部署策略。

    参数:
        prefix: 路由前缀，如 "/v1" 或 "/v2"
        include_deprecated: 是否注册已过时的 GET /asr/{task_id}（仅 v1 保留以兼容旧客户端）
    """
    r = APIRouter(prefix=prefix)
    dep = [Depends(verify_api_key)]
    r.add_api_route("/asr", submit_asr, methods=["POST"],
                    response_model=ASRResponse, dependencies=dep)
    if prefix == "/v2":
        r.add_api_route("/asr/sync", sync_asr, methods=["POST"], dependencies=dep)
        r.add_api_route("/policy", get_policy, methods=["GET"],
                        response_model=ServicePolicy, dependencies=dep)
    r.add_api_route("/audio/tag", tag_audio, methods=["POST"], dependencies=dep)
    r.add_api_route("/tasks", list_tasks_v2 if prefix == "/v2" else list_tasks,
                    methods=["GET"], name="list_tasks", response_model=TaskListResponse, dependencies=dep)
    r.add_api_route("/tasks/{task_id}", get_task_detail_v2 if prefix == "/v2" else get_task_detail, methods=["GET"],
                    name="get_task_detail", response_model=TaskStatusResponse, dependencies=dep)
    r.add_api_route("/tasks/{task_id}", cancel_asr_v2 if prefix == "/v2" else cancel_asr, methods=["DELETE"],
                    name="cancel_asr", response_model=CancelResponse, dependencies=dep)
    if include_deprecated:
        r.add_api_route("/asr/{task_id}", get_task_status, methods=["GET"],
                        response_model=TaskStatusResponse, dependencies=dep, deprecated=True)
    return r
