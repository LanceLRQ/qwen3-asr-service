"""服务和 Python 直调共用的离线装配。仅按所选模式加载引擎依赖。"""
import logging
import os
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial

from app import config as cfg
from app.offline import OfflineASR
from app.pipeline.itn import apply_itn, load_itn
from app.runtime.capabilities import feature_sources
from app.runtime.device import detect_device, resolve_device, auto_select_model_size, should_disable_align

logger = logging.getLogger(__name__)


@dataclass
class Models:
    """Web 入口还需将这些实例借给实时会话、声纹管理和音频标注。"""
    device: str
    model_size: str | None
    backend: str
    asr: object
    vad: object = None
    punc: object = None
    aligner: object = None
    speaker: object = None
    speaker_service: object = None
    speaker_store: object = None
    speaker_tag_mismatch: bool = False
    tagger: object = None
    scene_map: dict | None = None


def _load(engine, resources):
    engine.load()
    unload = getattr(engine, "unload", None)
    if unload is not None:
        resources.callback(unload)
    return engine


def _load_standard(args, device, vram_gb, resources):
    from app.engines.qwen_asr_engine import QwenASREngine
    from app.engines.vad_engine import VADEngine
    from app.engines.punc_engine import PuncEngine
    from app.pipeline.audio_preprocessor import check_ffmpeg

    check_ffmpeg()
    is_cpu = device == "cpu"
    remote = cfg.SERVE_MODE == "remote"
    model_size = None if remote else args.model_size or auto_select_model_size(vram_gb)
    enable_align = not remote and args.enable_align
    if enable_align and should_disable_align(device, vram_gb):
        logger.warning("当前设备条件不满足，强制关闭对齐模型")
        enable_align = False

    logger.info(
        f"运行配置: device={device}, model_size={model_size}, "
        f"align={enable_align}, punc={args.enable_punc}"
    )

    # 加载引擎
    device_map = "cuda:0" if device == "cuda" else "cpu"

    vad_engine = _load(VADEngine(), resources)
    if remote:
        from app.engines.remote_asr_engine import RemoteASREngine
        asr_engine = RemoteASREngine(args.remote_base_url, args.remote_model,
                                     args.remote_api_key, args.remote_timeout,
                                     word_timestamps=getattr(args, "remote_word_timestamps", False))
        asr_backend = "remote"
    elif is_cpu:
        from app.engines.openvino_asr_engine import OpenVINOASREngine
        asr_engine = OpenVINOASREngine(model_size=model_size)
        asr_backend = "openvino"
    else:
        asr_engine = QwenASREngine(
            model_size=model_size,
            device=device_map,
            enable_align=enable_align,
            asr_batch_size=cfg.ASR_BATCH_SIZE,
        )
        asr_backend = "qwen_asr"
    _load(asr_engine, resources)

    aligner = None
    if remote and getattr(args, "remote_enable_align", False):
        from app.engines.forced_alignment import ForcedAlignment
        try:
            aligner = ForcedAlignment.load(device_map)
        except Exception as e:
            logger.warning("独立对齐器加载失败，降级为仅转写: %s", e)
    elif asr_backend == "qwen_asr":
        aligner = getattr(asr_engine, "aligner", None)

    punc_engine = None
    if args.enable_punc:
        try:
            punc_engine = _load(PuncEngine(), resources)
        except Exception as e:
            logger.warning(f"标点模型加载失败，降级为无标点模式: {e}")

    # 音频标注引擎（可选）：加载失败降级关闭，不影响转写主链路（容错对齐说话人）
    tagger = None
    if cfg.ENABLE_AUDIO_TAGGING:
        if cfg.AUDIO_TAGGING_ENGINE == "panns":
            from app.engines.panns_tagger_engine import PANNsTaggerEngine
            tagger = PANNsTaggerEngine(
                variant=cfg.AUDIO_TAGGING_PANNS_VARIANT, device=device_map)
        elif cfg.AUDIO_TAGGING_ENGINE == "yamnet":
            from app.engines.yamnet_tagger_engine import YamnetTaggerEngine
            tagger = YamnetTaggerEngine()
        else:
            logger.error(
                f"未知音频标注引擎 '{cfg.AUDIO_TAGGING_ENGINE}'（可选 panns/yamnet），已降级关闭")
        if tagger is not None:
            try:
                _load(tagger, resources)
            except Exception as e:
                logger.warning(f"音频标注引擎加载失败，已降级关闭: {e}")
                tagger = None
    tagging_enabled = tagger is not None

    # 自定义场景映射（可选）：加载失败回退内置默认，不中断启动
    scene_map = None
    if tagging_enabled and cfg.SCENE_MAP_FILE:
        from app.runtime import scene_mapper
        try:
            scene_map = scene_mapper.load_scene_map(cfg.SCENE_MAP_FILE)
            logger.info(f"已加载自定义场景映射: {cfg.SCENE_MAP_FILE}（{len(scene_map)} 桶）")
        except Exception as e:
            logger.error(f"自定义场景映射加载失败，回退内置默认: {e}")

    return Models(device, model_size, asr_backend, asr_engine, vad=vad_engine,
                  punc=punc_engine, aligner=aligner, tagger=tagger, scene_map=scene_map)


def _load_vllm(args, device, vram_gb, resources):
    if device != "cuda":
        raise RuntimeError(f"serve-mode=vllm 需要 CUDA 设备，当前解析为 {device}")
    if cfg.ENABLE_AUDIO_TAGGING:
        logger.warning("音频标注在 vLLM 模式暂未接入，已忽略本次开关")
    model_size = args.model_size or auto_select_model_size(vram_gb)
    from app.engines.vllm_asr_engine import VLLMASREngine

    engine = VLLMASREngine(
        model_size=model_size,
        gpu_memory_utilization=cfg.VLLM_GPU_MEMORY_UTILIZATION,
        max_model_len=cfg.VLLM_MAX_MODEL_LEN,
        chunk_size_sec=cfg.VLLM_CHUNK_SIZE_SEC,
        unfixed_chunk_num=cfg.VLLM_UNFIXED_CHUNK_NUM,
        unfixed_token_num=cfg.VLLM_UNFIXED_TOKEN_NUM,
        enable_align=cfg.VLLM_ENABLE_ALIGN,
        align_device=cfg.VLLM_ALIGN_DEVICE,
        infer_batch_size=cfg.VLLM_INFER_BATCH_SIZE,
    )
    return Models(device, model_size, "vllm", _load(engine, resources))


def _load_speaker(args, models, resources):
    if cfg.ENABLE_SPEAKER:
        from app.engines.speaker_embedding_engine import SpeakerEmbeddingEngine
        try:
            models.speaker = _load(SpeakerEmbeddingEngine(), resources)
        except Exception as e:
            logger.warning(f"说话人引擎加载失败，已降级关闭: {e}")
    if models.backend == "vllm" and models.speaker is not None:
        from app.runtime.energy_vad import EnergyVAD
        models.vad = EnergyVAD(energy_floor_dbfs=cfg.VLLM_ENERGY_FLOOR_DBFS)

    if not getattr(args, "enable_speaker_db", False):
        return
    if models.speaker is None:
        logger.error("声纹库需要 --enable-speaker 且说话人引擎加载成功，已降级关闭")
        return
    if not cfg.API_KEY:
        logger.error("声纹库要求配置 api_key，已降级关闭")
        return

    from app.runtime.speaker_store import SpeakerStore
    from app.runtime.speaker_service import SpeakerService

    try:
        tag = SpeakerEmbeddingEngine.MODEL_TAG
        store = SpeakerStore(os.path.join(cfg.BASE_DIR, cfg.SPEAKER_DB_PATH), model_tag=tag)
        resources.callback(store.close)
        models.speaker_tag_mismatch = not store.check_model_tag(tag)
        if models.speaker_tag_mismatch:
            logger.error("声纹库 model_tag 失配，登记和识别已禁用，保留管理端点")
        models.speaker_service = SpeakerService(store, models.speaker, models.vad)
        models.speaker_store = store
    except Exception as e:
        logger.error("声纹库初始化失败，已降级关闭: %s", e)


def load_offline(args):
    """一次装配返回可调用流程和供 Web 复用的模型，失败时回收已加载的资源。"""
    info = detect_device()
    device = resolve_device(args.device, device_info=info)
    vllm = cfg.SERVE_MODE == "vllm"
    with ExitStack() as resources:
        load = _load_vllm if vllm else _load_standard
        models = load(args, device, info.get("vram_gb"), resources)
        _load_speaker(args, models, resources)
        linked = None if models.speaker_tag_mismatch else models.speaker_service
        if vllm:
            from app.runtime.vllm_offline import run_vllm_offline
            run = partial(run_vllm_offline, models.asr, speaker_engine=models.speaker,
                          speaker_service=linked, energy_vad=models.vad)
        else:
            from app.pipeline.asr_pipeline import ASRPipeline
            run = ASRPipeline(
                asr_engine=models.asr, vad_engine=models.vad, aligner=models.aligner,
                punc_engine=models.punc, speaker_engine=models.speaker, speaker_service=linked,
                tagger=models.tagger, scene_map=models.scene_map,
            ).run

        native = models.asr.capabilities
        remote = models.backend == "remote"
        vad = models.vad.source if models.vad else None
        if vllm:
            vad = "silero+energy" if models.vad else "silero"
        capabilities = {
            "mode": cfg.SERVE_MODE,
            "offline_api": native.offline,
            "languages_auto": not remote,
            "features": feature_sources(
                vad=vad,
                punctuation=native.punctuation, restore=models.punc is not None,
                word_timestamps=native.word_timestamps or (None if remote else False),
                align=models.aligner is not None or (vllm and native.word_timestamps),
                speaker=models.speaker is not None),
            "word_timestamps": native.word_timestamps or models.aligner is not None,
            "speaker_labels": models.speaker is not None,
            "speaker_identification": linked is not None,
            "audio_tagging": models.tagger is not None,
            "scene": models.tagger is not None and cfg.SCENE_ENABLE,
        }
        normalizer = load_itn() if getattr(args, "enable_itn", False) else None
        prompts = models.backend in ("qwen_asr", "vllm")
        capabilities["features"].update({
            "context": dict(native=prompts, auxiliary=None, can_disable=True),
            "hotwords": dict(native=False, auxiliary="context" if prompts else None, can_disable=True),
            "itn": dict(native=False, auxiliary="wetext" if normalizer else None, can_disable=True),
        })

        def transcribe(path, *, language=None, options=None, cancelled=None, **kwargs):
            # 仅在本次请求内使用提示，未验证的后端（尤其 remote）不接收业务词。
            opts = options or {}
            ignored = [] if prompts else [k for k in ("context", "hotwords") if k in opts]
            if ignored:
                opts = {k: v for k, v in opts.items() if k not in ignored}
            result = run(path, language=language, options=opts, cancelled=cancelled, **kwargs)
            if ignored:
                result.setdefault("warnings", []).extend(ignored)
            if opts.get("with_itn"):
                apply_itn(result, normalizer, language, cancelled)
            return result

        return OfflineASR(transcribe, capabilities, args=args, resources=resources.pop_all()), models
