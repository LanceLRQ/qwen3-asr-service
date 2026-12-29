"""实时兼容 WS 共享骨架（OpenAI Realtime / DashScope Realtime 复用）。

v2 的 ws_routes.stream 是已稳定的紧耦合 handler，不侵入它；这里另起一份骨架，把
最易出错的部分集中一处：鉴权 / acquire 准入 / 收发解耦消费 / 帧大小·积压上限 /
会话超时 / 连接复用 / finally release。协议差异全部收进 adapter（每连接一个实例）。

adapter 鸭子接口：
  reusable: bool                         # end 后是否保持连接等下一轮（仅 Paraformer 复用）
  async on_open(ws, backend)             # OpenAI / Qwen 发 session.created，拒绝连接时返回 False
  classify(m) -> (kind, payload)         # starlette receive dict → kind∈{configure,audio,flush,end,error,ignore}
                                         #   configure→cfg dict；audio→PCM bytes；error→协议错误事件
  async on_configured(ws, warnings)      # OpenAI / Qwen session.updated，Paraformer task-started
  translate_finals(final) -> list[dict]  # 自动模式下发 completed / result-generated，手动模式暂存
  translate_partials(p) -> list[dict]    # （可选，R2）一条 partial → 增量事件；未实现 = R1 finals-only
  translate_vad_start(f) -> list[dict]   # （可选）后端 emit_vad_events 的 VAD 起点 → 协议事件
  translate_vad_end(f) -> list[dict]     # （可选）VAD 终点（含句末提交）；未实现则跳过
  translate_error(code, message, *, fatal=False) -> dict
  prepare_config / on_audio / on_commit / finish_commit / transcription_failed
                                         # OpenAI / Qwen 在消费侧串行处理配置、音频边界和提交终态
  async on_finish(ws)                    # Paraformer task-finished / Qwen session.finished
"""
import asyncio
import logging
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect

import app.config as cfg
from app.api.ws_routes import release_stream_session, verify_ws_token
from app.engines.asr_result import TranscriptionError

logger = logging.getLogger(__name__)

# 活动后端（与 v2 共享同一 StreamBackend 实例；并发计数同源），由 main.py 注入
_backend = None


def init_compat_ws(backend):
    """注入实时兼容用活动后端（None=未启用实时，端点不挂载）。"""
    global _backend
    _backend = backend


async def _run_round(ws: WebSocket, adapter, session, deadline, loop) -> bool:
    """收到 disconnect、处理失败或超时，均立即结束本轮并取消另一侧。"""
    # 字节上限继续限制音频。队列额外限制连续的无音频控制消息。
    frame_q: asyncio.Queue = asyncio.Queue(maxsize=256)
    backlog = 0

    handlers = {
        "vad_start": getattr(adapter, "translate_vad_start", None),
        "vad_end": getattr(adapter, "translate_vad_end", None),
        "partial": getattr(adapter, "translate_partials", None),
        "scene": getattr(adapter, "translate_scene", None),
        "final": adapter.translate_finals,
    }

    async def _emit(f):
        translate = handlers.get(f.get("type"))
        if translate:
            for ev in translate(f):
                await ws.send_json(ev)

    async def _consume():
        nonlocal backlog
        configured = False
        while True:
            kind, payload = await frame_q.get()
            if kind == "error":
                # 拒绝这一帧，不触碰已排队音频或重置会话。
                await ws.send_json(payload)
                continue
            if kind == "configure":
                pending = getattr(adapter, "has_audio", False)
                if pending and getattr(adapter, "allow_silent_update", False):
                    pending = getattr(session, "has_pending_audio", True)
                if pending:
                    await ws.send_json(adapter.translate_error(
                        "invalid_config", "请等待自动断句或完成手动提交后再更新配置"))
                    continue
                try:
                    if hasattr(adapter, "prepare_config"):
                        payload = adapter.prepare_config(payload)
                    warnings = session.configure(payload)
                except ValueError as e:
                    await ws.send_json(adapter.translate_error("invalid_config", str(e), fatal=True))
                    await ws.close(code=1008)
                    return False
                configured = True
                await adapter.on_configured(ws, warnings)
                continue
            if kind == "end":
                # Qwen 已 commit / 自动收句时不再冲刷。Paraformer 仍由 finish-task 收尾。
                if getattr(adapter, "has_audio", True):
                    async for f in session.flush():
                        await _emit(f)
                await adapter.on_finish(ws)
                return adapter.reusable
            if kind == "flush":
                if not await adapter.on_commit(ws):
                    continue
                async for f in session.flush():
                    await _emit(f)
                for ev in adapter.finish_commit():
                    await ws.send_json(ev)
                continue
            if hasattr(adapter, "on_audio"):
                if not configured:
                    session.configure(adapter.prepare_config({}))
                    configured = True
                adapter.on_audio(len(payload))
            try:
                async for f in session.feed_audio(payload):
                    await _emit(f)
                # 一包内可能既有上一句的 final，也有尚未触发 VAD start 的下一句。
                # 等后端裁掉已识别的音频后再判断，避免将剩余语音当作空缓冲。
                if getattr(adapter, "has_audio", None) is False:
                    adapter.has_audio = getattr(session, "has_pending_audio", False)
            except (WebSocketDisconnect, TranscriptionError):
                raise
            except Exception:
                if hasattr(adapter, "transcription_failed"):
                    raise
                logger.warning("[compat-ws] 音频处理失败", exc_info=True)
                await ws.send_json(adapter.translate_error("feed_failed", "音频处理失败"))
            finally:
                backlog -= len(payload)

    async def _receive():
        nonlocal backlog
        while True:
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                return False
            kind, payload = adapter.classify(m)
            if kind == "ignore":
                continue
            if kind == "audio":
                if not payload:
                    continue
                if len(payload) > cfg.STREAM_MAX_FRAME_BYTES:
                    await ws.send_json(adapter.translate_error(
                        "frame_too_large", f"单帧超过上限 {cfg.STREAM_MAX_FRAME_BYTES} 字节"))
                    continue
                if backlog + len(payload) > cfg.STREAM_MAX_BACKLOG_BYTES:
                    await ws.send_json(adapter.translate_error(
                        "backlog_overflow", "服务端处理积压超限，请降低推流速率", fatal=True))
                    await ws.close(code=1008)
                    return False
                backlog += len(payload)
            await frame_q.put((kind, payload))
            if kind == "end":
                # 本轮结束前不接收下一轮 run-task，避免 task_id 串到前一轮。
                return await consume_task

    consume_task = asyncio.create_task(_consume())
    receive_task = asyncio.create_task(_receive())
    try:
        done, _ = await asyncio.wait(
            (consume_task, receive_task), timeout=deadline - loop.time(),
            return_when=asyncio.FIRST_COMPLETED)
        if not done:
            raise asyncio.TimeoutError
        if consume_task in done:
            return consume_task.result()
        return receive_task.result()
    finally:
        for task in (receive_task, consume_task):
            task.cancel()
        # 连接关闭时外层 ASGI 任务也可能被取消。让子任务完成清理，保留外层取消原因。
        await asyncio.shield(asyncio.gather(receive_task, consume_task, return_exceptions=True))


async def run_compat_ws(ws: WebSocket, adapter) -> None:
    """实时兼容 WS 主骨架：鉴权 → 准入 → 多轮会话循环 → finally 释放。"""
    if not await verify_ws_token(ws):
        await ws.close(code=1008)
        return
    backend = _backend
    if backend is None:
        await ws.close(code=1011)
        return
    if not await backend.acquire():
        await ws.close(code=1013)
        return

    sid = uuid4().hex
    session = None
    try:
        await ws.accept()
        session = backend.create_session(sid)
        if await adapter.on_open(ws, backend) is False:
            return  # 协议拒绝握手并已关闭连接
        logger.info(f"[compat-ws] accepted sid={sid[:8]} adapter={type(adapter).__name__}")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + cfg.STREAM_MAX_SESSION_SECONDS
        while True:
            reuse = await _run_round(ws, adapter, session, deadline, loop)
            if not reuse:
                break
            # 连接复用：沿用同一 session（下一轮 run-task 的 configure 会重置缓冲/VAD/seg_id），
            # 不新建——避免多 session 缓冲堆积，且 acquire/release 计数始终配对一次
    except WebSocketDisconnect:
        pass
    except asyncio.TimeoutError:
        logger.info(f"[compat-ws] 会话超时关闭 (>{cfg.STREAM_MAX_SESSION_SECONDS}s) sid={sid[:8]}")
        try:
            await ws.send_json(adapter.translate_error("session_timeout", "会话超时", fatal=True))
            await ws.close(code=1008)
        except Exception:
            pass
    except Exception as e:
        logger.error(f"[compat-ws] 会话异常: {e}", exc_info=True)
        try:
            if session is not None and hasattr(adapter, "transcription_failed"):
                await ws.send_json(adapter.transcription_failed())
            else:
                await ws.send_json(adapter.translate_error("internal", "内部错误", fatal=True))
            await ws.close(code=1011)
        except Exception:
            pass
    finally:
        await release_stream_session(backend, session)
