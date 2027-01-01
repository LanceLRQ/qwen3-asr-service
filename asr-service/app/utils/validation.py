"""会话/请求级可覆盖参数的类型转换 + 范围钳制（WS start 与离线 Form 共用）。

策略：
- 参数本身非法（类型错 / 越界）→ 抛 ValueError（调用方据此回 invalid_config / 400）。
- 参数合法但服务端未启用对应功能 → 不在此处理，由调用方收集为 warnings 软提示。
"""

from app.utils.language import to_engine_language


# ─── 可覆盖参数的服务端硬边界（防滥用）───
SPK_THRESHOLD_RANGE = (0.2, 0.9)        # 在线归簇余弦阈值（实测可用 [0.35,0.65]，放宽留余量）
SPK_MIN_SEG_RANGE = (0, 10000)          # ms，短段门槛
SPK_MAX_RANGE = (1, 50)                 # 说话人上限（资源界）
MAX_SEGMENT_SEC_RANGE = (1, 60)         # s，实时长句兜底切分
MAX_SEGMENT_RANGE = (1, 30)             # s，离线 VAD 切片合并
MAX_END_SILENCE_RANGE = (200, 2000)     # ms，断句尾静音
CHUNK_SIZE_SEC_RANGE = (0.5, 5.0)       # s，vLLM 实时解码块长
SPK_ID_THRESHOLD_RANGE = (0.0, 1.0)     # 1:N 开集识别阈
SPK_ID_MARGIN_RANGE = (0.0, 1.0)        # top1-top2 margin
ENERGY_FLOOR_RANGE = (-90.0, 0.0)       # dBFS（满量程参考，≤0）
SNR_MIN_RANGE = (0.0, 40.0)             # dB；0=关闭 SNR 门


def coerce_num_in_range(value, rng, name, *, cast=float):
    """数值参数：类型转换 + 范围校验，越界/非数值抛 ValueError（布尔不视为数值）。"""
    lo, hi = rng
    if isinstance(value, bool):
        raise ValueError(f"{name} 非法: {value!r}")
    try:
        v = cast(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 非法: {value!r}")
    if not (lo <= v <= hi):
        raise ValueError(f"{name} 必须在 [{lo}, {hi}] 范围内，收到 {v}")
    return v


def parse_bool(value, default, name):
    """布尔开关：None=沿用默认；非布尔抛 ValueError。"""
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"{name} 必须为布尔值，收到 {value!r}")
    return value


def normalize_request(
    *, language: str | None = None, identify_speakers: bool = False,
    return_speaker_id: bool = False, with_punc: bool | None = None,
    with_words: bool | None = None, diarize: bool | None = None,
    max_segment: int | None = None, speaker_id_threshold: float | None = None,
    speaker_id_margin: float | None = None, scene_preset: str | None = None,
    context: str | None = None, hotwords: list[str] | None = None, with_itn: bool = False,
) -> dict:
    """原生 HTTP 和 Python 共用的离线请求边界。省略的开关由流水线决定默认值。"""
    for name, value in (("language", language), ("scene_preset", scene_preset), ("context", context)):
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{name} 必须为字符串")
    for name, value in (("identify_speakers", identify_speakers),
                        ("return_speaker_id", return_speaker_id), ("with_itn", with_itn)):
        if not isinstance(value, bool):
            raise ValueError(f"{name} 必须为布尔值")

    options = {}
    if with_itn:
        options["with_itn"] = True
    if context and context.strip():
        context = context.strip()
        if len(context) > 512:
            raise ValueError("context 最多 512 个字符")
        options["context"] = context
    if hotwords is not None:
        if not isinstance(hotwords, list) or not all(isinstance(w, str) for w in hotwords):
            raise ValueError("hotwords 必须为字符串列表")
        words = list(dict.fromkeys(w.strip() for w in hotwords if w.strip()))
        if len(words) > 64 or any(len(w) > 64 for w in words):
            raise ValueError("hotwords 最多 64 个词，每个词最多 64 个字符")
        if words:
            options["hotwords"] = words
            if len(recognition_context(options)) > 1024:
                raise ValueError("context 和 hotwords 合并后最多 1024 个字符")
    for name, value in (("with_punc", with_punc), ("with_words", with_words), ("diarize", diarize)):
        if value is not None:
            options[name] = parse_bool(value, None, name)
    if return_speaker_id:
        options["return_speaker_id"] = True
    if max_segment is not None:
        if not isinstance(max_segment, int):
            raise ValueError("max_segment 必须为整数")
        options["max_segment"] = coerce_num_in_range(
            max_segment, MAX_SEGMENT_RANGE, "max_segment", cast=int)
    for name, value, bounds in (
        ("speaker_id_threshold", speaker_id_threshold, SPK_ID_THRESHOLD_RANGE),
        ("speaker_id_margin", speaker_id_margin, SPK_ID_MARGIN_RANGE),
    ):
        if value is not None:
            if not isinstance(value, (int, float)):
                raise ValueError(f"{name} 必须为数值")
            options[name] = coerce_num_in_range(value, bounds, name)
    if scene_preset is not None:
        options["scene_preset"] = scene_preset
    return {"language": to_engine_language(language), "identify_speakers": identify_speakers,
            "options": options}


def recognition_context(options):
    scene = options.get("context", "")
    words = " ".join(options.get("hotwords", []))
    return "\n".join(part for part in (scene, words) if part)
