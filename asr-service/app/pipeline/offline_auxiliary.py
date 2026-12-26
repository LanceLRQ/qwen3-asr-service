"""两种离线流程共用的辅助步骤。VAD 输入为毫秒，滑窗、分段与词时间为秒。"""
import logging

import soundfile as sf

from app.engines.forced_alignment import valid_words

logger = logging.getLogger(__name__)


def diarize_audio(engine, wav_path, vad_segments, settings, cancelled):
    from app.engines.speaker_embedding_engine import make_windows
    from app.runtime.speaker_cluster import DiarizationResult, cluster_offline

    windows = []
    for start_ms, end_ms in vad_segments:
        windows.extend(make_windows(start_ms / 1000, end_ms / 1000))
    if not windows:
        return DiarizationResult([], [], [])
    # 限制谱聚类亲和矩阵的规模，保留原有的等间隔抽稀策略。
    if len(windows) > settings.SPEAKER_MAX_WINDOWS:
        stride = -(-len(windows) // settings.SPEAKER_MAX_WINDOWS)
        windows = windows[::stride]
    wav, _ = sf.read(wav_path, dtype="float32")  # 已转换为 16 kHz 单声道
    if cancelled and cancelled():
        return None
    embeddings = engine.embed_windows(wav, windows)
    if cancelled and cancelled():
        return None
    labels = cluster_offline(embeddings, max_speakers=settings.SPEAKER_MAX)
    return DiarizationResult(windows, labels, embeddings)


def label_speakers(diar, segments, service, opts, warnings, *, strict_untimed=False):
    """按最终句子投票。声纹库失败保留匿名标签，未命中不视为失败。"""
    for seg in segments:
        if strict_untimed and not seg.get("words"):
            label = diar.label_for(seg["start"], seg["end"], require_single=True)
        else:
            label = diar.label_for(seg["start"], seg["end"])
        if label is not None:
            seg["speaker"] = label
        else:
            # 块级标签只供分句参考，不能让静音间隙中的句子继承相邻语音的标签。
            seg.pop("speaker", None)
    if strict_untimed and any(not seg.get("words") for seg in segments):
        # 某一轮可能未识别到正文。即使其余段都有标签，也要提示丢失的说话人。
        if set(diar.labels_in_order) - {seg.get("speaker") for seg in segments}:
            warnings.append("diarize")
    if service is None:
        return diar.labels_in_order
    failed = []
    try:
        mapping = service.map_and_enroll_clusters(
            diar.clusters, failed_labels=failed, id_threshold=opts.get("speaker_id_threshold"),
            id_margin=opts.get("speaker_id_margin"))
    except Exception:
        logger.warning("声纹识别失败，保留匿名标签")
        warnings.append("identify_speakers")
        return diar.labels_in_order
    if failed:
        warnings.append("identify_speakers")
    by_label = {item["label"]: item for item in mapping}
    for seg in segments:
        match = by_label.get(seg.get("speaker"))
        if match and match.get("name"):
            seg["speaker_name"] = match["name"]
        if opts.get("return_speaker_id") and match and match.get("speaker_id"):
            seg["speaker_id"] = match["speaker_id"]
    return mapping


def finish_result(result, opts, warnings, *, speaker_enabled, identify_speakers, id_enabled):
    """按最终有声结果判断缺项，静音无需补齐。非法选项组合仍沿用原有配置提示。"""
    speech = [s for s in result["segments"] if s["text"].strip() not in ("", "[识别失败]")]
    for seg in speech:
        if seg.get("words") and not valid_words(seg["text"], seg["words"], seg["start"], seg["end"]):
            del seg["words"]
        if not seg.get("words") and opts.get("with_words", result["align_enabled"]):
            warnings.append("with_words")
    # 只有正时长的句子能按重叠时长投票。整次分离没有产出时仍要提示。
    if speech and opts.get("diarize", speaker_enabled) and (
            not result.get("speakers") or any(s["end"] > s["start"] and "speaker" not in s for s in speech)):
        warnings.append("diarize")
    if identify_speakers and (not id_enabled or "diarize" in warnings):
        warnings.append("identify_speakers")
    if not identify_speakers or "identify_speakers" in warnings:
        if opts.get("return_speaker_id"):
            warnings.append("return_speaker_id")
        if opts.get("speaker_id_threshold") is not None or opts.get("speaker_id_margin") is not None:
            warnings.append("speaker_id_threshold/margin")
    if warnings:
        result["warnings"] = list(dict.fromkeys(warnings))
    return result
