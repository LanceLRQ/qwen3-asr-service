from contextlib import ExitStack
import logging
import os
import sys
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse

from app.utils.logger import setup_logger
from app.utils.arg_schema import build_parser, ARG_SPECS, resolve_help_lang
import app.config as cfg
from app.utils.config_file import (
    apply_runtime_config as _apply_cli_config, merge_runtime_config, run_config_update,
)
from app.runtime.assembly import load_offline
from app.api.common_routes import init_common, build_common_router
from app.api.routes import init_routes, build_offline_router

logger = logging.getLogger(__name__)


def parse_args(argv=None):
    """解析 CLI 并应用配置链：schema 默认值 < 环境变量 < 配置文件 < CLI 显式参数。

    参数定义见 app/utils/arg_schema.py（单一 schema，argparse 全 SUPPRESS）；
    配置文件的发现/引导生成/校验/合并见 app/utils/config_file.py。
    --help 文案语言先于建 parser 判定（跟随 shell $LANG，--lang 可覆盖），见 resolve_help_lang。
    """
    return merge_runtime_config(_parse_cli(argv))


def _parse_cli(argv=None):
    """解析 CLI 为原始 Namespace（未合并配置链），供需要在合并前拦截元参数的入口使用。

    --help 文案语言先于建 parser 判定（跟随 shell $LANG，--lang 可覆盖），见 resolve_help_lang。
    """
    lang = resolve_help_lang(argv)
    return build_parser(lang).parse_args(argv)


# 值为 None 时回填的 cfg 真实默认值（"生效配置"不应打"(未指定)"误导成未生效）
_CFG_FALLBACK_ATTRS = {
    "host": "HOST", "port": "PORT", "max_queue_size": "MAX_QUEUE_SIZE",
    "max_stream_sessions": "MAX_STREAM_SESSIONS",
    "stream_asr_concurrency": "STREAM_ASR_CONCURRENCY",
}


def _log_effective_config(args):
    """启动时打印生效配置（四层合并结果），便于核对实际运行参数；api_key 脱敏。

    分组随 ArgSpec.group 声明走（新参数在定义处即归组）；None 值回填 cfg
    真实默认值并标注"(默认)"，model_size 标注"(自动选择)"（装配时按显存解析，
    结果见后续"运行配置"日志行）。
    输出只用 ASCII 字符（=/-/.）做边框与点线对齐——框线字符（─│┌）在部分
    控制台字体/缩放下半宽全宽不一致会走样，这里刻意避开。
    """
    def fmt(spec):
        val = getattr(args, spec.attr, None)
        if spec.key == "remote_api_key" and val:
            val = "****"
        elif spec.key == "api_key" and val:
            val = (val[:4] + "****") if len(val) > 4 else "****"
        if val is None:
            if spec.key in _CFG_FALLBACK_ATTRS:
                val = f"{getattr(cfg, _CFG_FALLBACK_ATTRS[spec.key])} (默认)"
            elif spec.key == "model_size":
                val = "(自动选择)"
            else:
                val = "(未指定)"
        dots = "." * max(2, 25 - len(spec.key))
        return f"    {spec.key} {dots} {val}"

    groups = {}
    order = []
    for spec in ARG_SPECS:
        if spec.group not in groups:
            groups[spec.group] = []
            order.append(spec.group)
        groups[spec.group].append(spec)

    bar = "=" * 62
    lines = ["", bar,
             "  Qwen3-ASR 生效配置（默认值 < 环境变量 < 配置文件 < CLI）",
             f"  配置文件: {cfg.CONFIG_FILE or '未使用'}",
             "-" * 62]
    for title in order:
        lines.append(f"  [{title}]")
        lines.extend(fmt(s) for s in groups[title])
    lines.append(bar)
    logger.info("\n".join(lines))


def create_app(args=None) -> FastAPI:
    """创建并配置 FastAPI 应用，按 --serve-mode 分派装配。"""
    if args is None:
        args = parse_args()

    # 1. 配置日志
    setup_logger()
    logger.info("Qwen3-ASR Service 启动中...")
    _log_effective_config(args)

    # 2. 写入全局配置（模式无关）
    _apply_cli_config(args)

    serve_mode = getattr(args, "serve_mode", "standard")
    app = FastAPI(title="Qwen3-ASR Service", version=os.environ.get("APP_VERSION", "2.4.0"))
    # 响应压缩（vendored 前端库 1.7MB → ~426KB；仅作用于 HTTP，WS 不受影响）
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    try:
        service, models = load_offline(args)
    except (ImportError, RuntimeError) as e:
        logger.critical("离线引擎初始化失败: %s", e)
        raise SystemExit(1) from e

    with ExitStack() as startup:
        startup.callback(service.close)
        if serve_mode == "vllm":
            _assemble_vllm(app, args, service, models)
        else:
            _assemble_standard(app, args, service, models)
        _mount_root(app)
        startup.pop_all()

    @app.on_event("shutdown")
    def on_shutdown():
        logger.info("收到终止信号，正在安全关闭服务...")
        service.close()
        logger.info("Qwen3-ASR Service 已安全退出")

    logger.info(f"Qwen3-ASR Service 就绪（serve-mode={serve_mode}），监听 {cfg.HOST}:{cfg.PORT}")
    return app


def _mount_root(app: FastAPI) -> None:
    """根路径：已启用 Web UI 则跳转，否则回服务索引（避免空白/404）。"""

    @app.get("/", include_in_schema=False)
    async def root():
        if cfg.ENABLE_WEB:
            return RedirectResponse(url="/web-ui")
        return {
            "service": "Qwen3-ASR Service",
            "version": app.version,
            "mode": cfg.SERVE_MODE,
            "health": "/v2/health",
            "capabilities": "/v2/capabilities",
            "web_ui": "未启用，启动加 --web 开启 / disabled, start with --web",
        }


def _assemble_standard(app, args, service, models):
    remote = cfg.SERVE_MODE == "remote"
    asr_engine, vad_engine, punc_engine = models.asr, models.vad, models.punc
    speaker_engine = models.speaker
    tagger, scene_map = models.tagger, models.scene_map
    speaker_service = models.speaker_service
    speaker_store = models.speaker_store
    speaker_tag_mismatch = models.speaker_tag_mismatch
    speaker_db_enabled = service.capabilities["speaker_identification"]
    linked_speaker_service = speaker_service if speaker_db_enabled else None
    enable_punc = punc_engine is not None
    stream_enabled = cfg.ENABLE_STREAM
    stream_backend = None
    incremental_remote = stream_enabled and remote and bool(args.remote_stream_url)
    session_limit = 1 if incremental_remote else cfg.MAX_STREAM_SESSIONS
    if incremental_remote:
        from app.runtime.remote_stream_session import RemoteStreamBackend
        stream_backend = RemoteStreamBackend(
            args.remote_stream_url, args.remote_timeout, max_sessions=session_limit,
            max_utterance_sec=cfg.STREAM_MAX_SEGMENT_SEC)
    elif stream_enabled:
        from app.runtime.stream_session import VadOfflineBackend
        stream_backend = VadOfflineBackend(
            asr_engine, vad_engine, punc_engine, mode=cfg.SERVE_MODE,
            speaker=None if remote else speaker_engine,
            speaker_service=linked_speaker_service,
            max_sessions=cfg.MAX_STREAM_SESSIONS,
            asr_concurrency=cfg.STREAM_ASR_CONCURRENCY,
            max_segment_sec=cfg.STREAM_MAX_SEGMENT_SEC,
            vad_chunk_ms=cfg.STREAM_VAD_CHUNK_MS,
            noise_filter=cfg.STREAM_NOISE_FILTER,
            energy_floor_dbfs=cfg.STREAM_ENERGY_FLOOR_DBFS,
            snr_min_db=cfg.STREAM_SNR_MIN_DB,
            tagger=tagger,
            scene_enable=cfg.SCENE_ENABLE,
            scene_enter_sec=cfg.SCENE_ENTER_SEC,
            scene_exit_sec=cfg.SCENE_EXIT_SEC,
            scene_silence_dbfs=cfg.SCENE_SILENCE_DBFS,
            scene_vocal_priority=cfg.SCENE_VOCAL_PRIORITY,
            scene_singing_min=cfg.SCENE_SINGING_MIN,
            scene_singing_bias=cfg.SCENE_SINGING_BIAS,
            scene_weights=cfg.SCENE_WEIGHTS or None,
            tag_interval_ms=cfg.AUDIO_TAGGING_INTERVAL_MS,
            tag_topk=cfg.AUDIO_TAGGING_TOPK,
            scene_map=scene_map,
        )
    if stream_backend is not None:
        service.resources.callback(stream_backend.shutdown)
    task_manager = service.tasks
    task_store = service.task_store

    # 构建服务信息（mode-aware，供 /health、/capabilities 使用）
    from app.runtime import scene_mapper
    stream_caps = stream_backend.capabilities if stream_backend is not None else {}
    capabilities = {
        **service.capabilities,
        "scene_preset": cfg.SCENE_PRESET,
        "scene_presets": list(scene_mapper.SCENE_PRESETS.keys()),
        "stream": {
            "enabled": stream_enabled,
            "max_sessions": session_limit if stream_enabled else 0,
            "backend": stream_backend.backend if stream_enabled else None,
            "path": "/v2/asr/stream" if stream_enabled else None,
            "partial_results": stream_caps.get("partial_results", False),
            "word_timestamps": stream_caps.get("word_timestamps", False),
            "speaker_labels": stream_caps.get("speaker_labels", False),
            "scene": stream_caps.get("scene", False),
        },
        # 可覆盖参数的当前生效默认值（反映实际配置，供 Web UI 占位提示）
        "defaults": {
            "max_segment": cfg.MAX_SEGMENT_DURATION,
            "max_end_silence_ms": cfg.VAD_MAX_SILENCE,
            "max_segment_sec": cfg.STREAM_MAX_SEGMENT_SEC,
            "speaker_threshold": cfg.SPEAKER_THRESHOLD,
            "speaker_min_seg_ms": cfg.SPEAKER_MIN_SEG_MS,
            "speaker_max": cfg.SPEAKER_MAX,
            "speaker_id_threshold": cfg.SPEAKER_ID_THRESHOLD,
            "speaker_id_margin": cfg.SPEAKER_ID_MARGIN,
            "energy_floor_dbfs": cfg.STREAM_ENERGY_FLOOR_DBFS,
            "snr_min_db": cfg.STREAM_SNR_MIN_DB,
            "audio_tagging_engine": cfg.AUDIO_TAGGING_ENGINE,
            "audio_tagging_panns_variant": cfg.AUDIO_TAGGING_PANNS_VARIANT,
        },
    }
    if remote:
        compat_stream = stream_enabled and (cfg.ENABLE_OPENAI_API or cfg.ENABLE_DASHSCOPE_API)
        capabilities["compat"] = {
            "openai": cfg.ENABLE_OPENAI_API,
            "dashscope": cfg.ENABLE_DASHSCOPE_API,
            "realtime": compat_stream,
            "realtime_partial": compat_stream and capabilities["stream"]["partial_results"],
        }
    service_info = {
        "status": "ready",
        "mode": cfg.SERVE_MODE,
        "device": models.device,
        "model_size": models.model_size,
        "align_enabled": capabilities["word_timestamps"],
        "punc_enabled": enable_punc,
        "speaker_enabled": capabilities["speaker_labels"],
        "speaker_db_enabled": speaker_db_enabled,
        "audio_tagging_enabled": capabilities["audio_tagging"],
        "asr_backend": models.backend,
        "vad_backend": vad_engine.BACKEND,
        "punc_backend": punc_engine.BACKEND if enable_punc else "disabled",
        "config_file": cfg.CONFIG_FILE,
        "capabilities": capabilities,
    }

    if remote:
        service_info["remote_model"] = args.remote_model

    # 共性路由（两模式都挂）
    init_common(service_info)
    app.include_router(build_common_router("/v1"))
    app.include_router(build_common_router("/v2"))

    # 离线路由：v1（含 deprecated 别名）+ v2（同名复用）
    init_routes(task_manager, task_store, tagger=tagger, scene_map=scene_map, runner=service.runner)
    app.include_router(build_offline_router("/v1", include_deprecated=True))
    app.include_router(build_offline_router("/v2"))

    # 声纹库路由（仅 /v2）：无条件挂载——未启用/降级时端点统一 503
    from app.api.speaker_routes import init_speaker_routes, build_speakers_router
    init_speaker_routes(speaker_service, tag_mismatch=speaker_tag_mismatch)
    app.include_router(build_speakers_router())
    if speaker_db_enabled:
        logger.info(f"声纹库已启用：/v2/speakers*（{speaker_store.speaker_count} 人，"
                    f"自动登记={'开' if cfg.SPEAKER_AUTO_ENROLL else '关'}）")

    # 实时 Route B：按 --enable-stream 挂载统一端点 WS /v2/asr/stream
    if stream_backend is not None:
        from app.api.ws_routes import ws_router_stream, init_ws_stream
        init_ws_stream(stream_backend)
        app.include_router(ws_router_stream)
        logger.info("实时转写已启用：WS /v2/asr/stream（%s）", stream_backend.backend)

    # 兼容接口（/compat/*）：可选挂载，与 v1/v2 完全隔离（错误信封按异常类型分派）
    enable_openai = getattr(args, "enable_openai_api", False)
    enable_dashscope = getattr(args, "enable_dashscope_api", False)
    if enable_openai or enable_dashscope:
        from app.api.compat import init_compat
        from app.api.compat.errors import register_compat_exception_handlers
        init_compat(task_manager=task_manager, task_store=task_store,
                    backend=stream_backend, service_info=service_info)
        register_compat_exception_handlers(app)
    if enable_openai:
        from app.api.compat.openai_routes import build_openai_router
        app.include_router(build_openai_router())
        logger.info("OpenAI 兼容接口已启用：/compat/openai/v1/*")
        if stream_backend is not None:
            from app.api.compat.openai_ws_routes import build_openai_ws_router
            app.include_router(build_openai_ws_router())
            logger.info("OpenAI 实时兼容已启用：WS /compat/openai/v1/realtime")
        elif stream_enabled is False:
            logger.info("OpenAI 实时兼容未挂载：需 --enable-stream")
    if enable_dashscope:
        from app.api.compat.dashscope_routes import build_dashscope_router
        app.include_router(build_dashscope_router())
        logger.info("DashScope 兼容接口已启用：/compat/dashscope/api/v1/*")
        if stream_backend is not None:
            from app.api.compat.dashscope_ws_routes import build_dashscope_ws_router
            app.include_router(build_dashscope_ws_router())
            logger.info("DashScope 实时兼容已启用：WS /compat/dashscope/api-ws/v1/inference")
        elif stream_enabled is False:
            logger.info("DashScope 实时兼容未挂载：需 --enable-stream")

    # 条件挂载 Web UI
    if getattr(args, "web", False):
        from app.web.views import web_router, ASSETS_DIR, DOCS_MEDIA_DIR
        app.include_router(web_router)
        app.mount("/web-ui/assets", StaticFiles(directory=ASSETS_DIR), name="web-assets")
        if os.path.isdir(DOCS_MEDIA_DIR):
            app.mount("/web-ui/docs-media", StaticFiles(directory=DOCS_MEDIA_DIR), name="docs-media")
        cfg.ENABLE_WEB = True       # 根路径据此跳转 /web-ui（仅实际挂载时置位）
        logger.info(f"Web UI 已启用，访问 http://{cfg.HOST}:{cfg.PORT}/web-ui")

    logger.info(f"运行模式: {service_info}")


def _assemble_vllm(app, args, service, models):
    from app.runtime.vllm_stream_session import VllmStreamBackend
    from app.api.ws_routes import ws_router_stream, init_ws_stream

    engine = models.asr
    speaker_service = models.speaker_service
    speaker_store = models.speaker_store
    speaker_tag_mismatch = models.speaker_tag_mismatch
    speaker_db_enabled = service.capabilities["speaker_identification"]

    stream_backend = VllmStreamBackend(
        engine,
        max_sessions=cfg.MAX_STREAM_SESSIONS,
        concurrency=cfg.VLLM_CONCURRENCY,
        max_utterance_sec=cfg.VLLM_MAX_UTTERANCE_SEC,
        energy_floor_dbfs=cfg.VLLM_ENERGY_FLOOR_DBFS,
        end_silence_ms=cfg.VLLM_END_SILENCE_MS,
    )
    service.resources.callback(stream_backend.shutdown)
    init_ws_stream(stream_backend)
    app.include_router(ws_router_stream)

    task_manager = service.tasks
    task_store = service.task_store
    capabilities = {
        **service.capabilities,
        "stream": {
            "enabled": True,
            "backend": "vllm-native",
            "max_sessions": cfg.MAX_STREAM_SESSIONS,
            "path": "/v2/asr/stream",
            "partial_results": engine.capabilities.realtime_incremental,
            "word_timestamps": False,
            "speaker_labels": False,                   # 流式说话人仍无（仅离线，见能力对照）
        },
        # 离线可覆盖默认（Web UI 占位/对照用）；vLLM 无 FSMN，分段用标点优先
        "defaults": {
            "max_segment": cfg.MAX_SEGMENT_DURATION,
            "segment_gap_ms": cfg.VLLM_SEGMENT_GAP_MS,
            "speaker_max": cfg.SPEAKER_MAX,
            "speaker_id_threshold": cfg.SPEAKER_ID_THRESHOLD,
            "speaker_id_margin": cfg.SPEAKER_ID_MARGIN,
        },
        # 兼容接口（Phase 3）：据 --enable-openai-api/--enable-dashscope-api 实挂；vLLM 流式恒开，
        # 实时兼容随离线开关一并挂（无需 --enable-stream）。realtime_partial=R2 已下发增量
        # （DashScope 中间 result-generated 干净 / OpenAI delta best-effort，见兼容文档）
        "compat": {
            "openai": getattr(args, "enable_openai_api", False),
            "dashscope": getattr(args, "enable_dashscope_api", False),
            "realtime": getattr(args, "enable_openai_api", False)
            or getattr(args, "enable_dashscope_api", False),
            "realtime_partial": getattr(args, "enable_openai_api", False)
            or getattr(args, "enable_dashscope_api", False),
        },
    }
    service_info = {
        "status": "ready",
        "mode": "vllm",
        "device": models.device,
        "model_size": models.model_size,
        "align_enabled": engine.capabilities.word_timestamps,
        "punc_enabled": True,        # 模型原生标点（恒有，不可单独关；详见能力对照文档）
        "speaker_enabled": capabilities["speaker_labels"],
        "speaker_db_enabled": speaker_db_enabled,
        "asr_backend": "vllm",
        "config_file": cfg.CONFIG_FILE,
        "capabilities": capabilities,
    }

    init_common(service_info)
    app.include_router(build_common_router("/v1"))
    app.include_router(build_common_router("/v2"))

    # 离线路由：v1（含 deprecated 别名）+ v2（同名复用）——与 standard 同一套契约
    init_routes(task_manager, task_store, runner=service.runner)
    app.include_router(build_offline_router("/v1", include_deprecated=True))
    app.include_router(build_offline_router("/v2"))

    # 声纹库路由（仅 /v2）：无条件挂载——未启用/降级时端点统一 503（与 standard 同）
    from app.api.speaker_routes import init_speaker_routes, build_speakers_router
    init_speaker_routes(speaker_service, tag_mismatch=speaker_tag_mismatch)
    app.include_router(build_speakers_router())
    if speaker_db_enabled:
        logger.info(f"声纹库已启用：/v2/speakers*（{speaker_store.speaker_count} 人，"
                    f"自动登记={'开' if cfg.SPEAKER_AUTO_ENROLL else '关'}）")

    # 兼容接口（/compat/*，Phase 3）：离线复用 vLLM 任务层，实时复用 vLLM 流式后端。
    # 与 standard 唯一差异：vLLM 流式恒开，故实时兼容随离线开关挂载（无需 --enable-stream）；
    # 实时桥按协议映射 partial 和 final。compat 代码依赖中性，惰性导入。
    enable_openai = getattr(args, "enable_openai_api", False)
    enable_dashscope = getattr(args, "enable_dashscope_api", False)
    if enable_openai or enable_dashscope:
        from app.api.compat import init_compat
        from app.api.compat.errors import register_compat_exception_handlers
        init_compat(task_manager=task_manager, task_store=task_store,
                    backend=stream_backend, service_info=service_info)
        register_compat_exception_handlers(app)
    if enable_openai:
        from app.api.compat.openai_routes import build_openai_router
        from app.api.compat.openai_ws_routes import build_openai_ws_router
        app.include_router(build_openai_router())
        app.include_router(build_openai_ws_router())
        logger.info("OpenAI 兼容接口已启用：/compat/openai/v1/*（含实时 WS /realtime，整句下发）")
    if enable_dashscope:
        from app.api.compat.dashscope_routes import build_dashscope_router
        from app.api.compat.dashscope_ws_routes import build_dashscope_ws_router
        app.include_router(build_dashscope_router())
        app.include_router(build_dashscope_ws_router())
        logger.info("DashScope 兼容接口已启用：/compat/dashscope/api/v1/*"
                    "（含实时 WS /api-ws/v1/inference，整句下发）")

    # 条件挂载 Web UI（演示页已内置 partial→final 实时渲染）
    if getattr(args, "web", False):
        from app.web.views import web_router, ASSETS_DIR, DOCS_MEDIA_DIR
        app.include_router(web_router)
        app.mount("/web-ui/assets", StaticFiles(directory=ASSETS_DIR), name="web-assets")
        if os.path.isdir(DOCS_MEDIA_DIR):
            app.mount("/web-ui/docs-media", StaticFiles(directory=DOCS_MEDIA_DIR), name="docs-media")
        cfg.ENABLE_WEB = True
        logger.info(f"Web UI 已启用，访问 http://{cfg.HOST}:{cfg.PORT}/web-ui")

    logger.info(f"运行模式: {service_info}")
    logger.info("实时转写已启用：WS /v2/asr/stream（路线A / vllm-native，含 partial）")


app = None


def get_app():
    global app
    if app is None:
        app = create_app()
    return app


if __name__ == "__main__":
    cli_ns = _parse_cli()
    # --update-config：仅同步本地 config.yaml 后退出，不启动服务
    if getattr(cli_ns, "update_config", False):
        setup_logger()
        run_config_update(cli_ns.config, cli_ns.no_config,
                          getattr(cli_ns, "sync_all", False))
        sys.exit(0)
    args = merge_runtime_config(cli_ns)
    if args.host is not None:
        cfg.HOST = args.host
    if args.port is not None:
        cfg.PORT = args.port
    uvicorn.run(
        "app.main:get_app", host=cfg.HOST, port=cfg.PORT, reload=False, factory=True,
        # 实时流式：放宽 keepalive 与接收队列，配合应用层收发解耦/积压上限，
        # 避免推理负载高时 pong 读取延迟被误判为超时（1011 keepalive ping timeout）
        ws_ping_timeout=60,
        ws_max_queue=256,
    )
