"""两种离线流程共用的辅助步骤。VAD 输入为毫秒，滑窗、分段与词时间为秒。"""
import logging
import re
import unicodedata

import soundfile as sf

from app.engines.asr_result import ASRResult
from app.engines.forced_alignment import valid_words
from app.pipeline.sentence_segmenter import has_sentence_punctuation
from app.utils.validation import recognition_context

logger = logging.getLogger(__name__)


def _prompt_echo(text, duration, opts, *, first_text=None):
    def compact(value):
        # 短清单保留词间标点，避免把真实朗读的「甲、乙」判为复述。
        return "".join(value.split()).rstrip("。！？.!?").casefold()

    body = compact(text)
    scene = compact(opts.get("context", ""))
    words = opts.get("hotwords", [])
    vocabulary = compact("".join(words))
    if len(scene) >= 8 and body == scene:
        return True
    if scene and vocabulary and len(scene + vocabulary) >= 8 and body == compact(recognition_context(opts)):
        return True
    if len(words) >= 2 and vocabulary and body == vocabulary:
        # 「主变跳闸」可能是完整口令。仅在撤提示后仍读出同一短句时放行，空格分隔的清单仍拦截。
        confirmed = (first_text is not None and len(words) <= 3
                     and len(text.split()) == 1 and body == compact(first_text))
        return not confirmed

    # 短音频可能漏掉词表首尾、夹带标点。只拦截按原顺序连续复制过半清单，
    # 且至少 8 个词、每秒超过 3 个词的情况，避免影响正常术语密集的长句。
    count = max(8, len(words) // 2 + 1, int(duration * 3) + 1)
    if count > len(words):
        return False
    punctuation = re.compile(r"[，,。、！？!?；;：:.]")
    body = punctuation.sub("", body)
    terms = [punctuation.sub("", compact(w)) for w in words]
    for i in range(len(terms) - count + 1):
        run = terms[i:i + count]
        if all(run) and "".join(run) in body:
            return True
    return False


def retry_prompt_echo(text, duration, opts, warnings, retry, cancelled=None):
    """两种离线流程在对齐、分句前只撤去提示重试一次。未复述则保留原结果。"""
    if not _prompt_echo(text, duration, opts):
        return None
    if cancelled and cancelled():
        # 已完成的批次仍可能作为取消任务的部分结果返回。
        return ASRResult("[识别失败]")
    warnings.extend(key for key in ("context", "hotwords") if opts.get(key) and key not in warnings)
    try:
        result = retry()
        has_content = any(not ch.isspace() and not unicodedata.category(ch).startswith("P") for ch in result.text)
        if has_content and not _prompt_echo(result.text, duration, opts, first_text=text):
            return result
    except Exception:
        logger.warning("移除识别提示后重试失败，保留失败段")
    return ASRResult("[识别失败]")


def diarize_audio(engine, wav_path, vad_segments, settings, cancelled):
    from app.engines.speaker_embedding_engine import STEP_SEC, WIN_SEC, make_windows
    from app.runtime.speaker_cluster import AHC_SIM_THR, DiarizationResult, cluster_offline

    # 切窗全程用整数毫秒，避免带偏移的整窗因浮点误差多切一个尾窗。
    win_ms, step_ms = round(WIN_SEC * 1000), round(STEP_SEC * 1000)
    spans = []
    for start_ms, end_ms in vad_segments:
        for left, right in make_windows(start_ms, end_ms, win_ms, step_ms):
            spans.append((start_ms, left, right))
    if not spans:
        return DiarizationResult([], [], [])
    # 限制谱聚类亲和矩阵的规模，保留原有的等间隔抽稀策略。
    if len(spans) > settings.SPEAKER_MAX_WINDOWS:
        stride = -(-len(spans) // settings.SPEAKER_MAX_WINDOWS)
        spans = spans[::stride]
    windows = [(left / 1000, right / 1000) for _, left, right in spans]
    wav, _ = sf.read(wav_path, dtype="float32")  # 已转换为 16 kHz 单声道
    if cancelled and cancelled():
        return None
    embeddings = engine.embed_windows(wav, windows)
    if cancelled and cancelled():
        return None
    labels = cluster_offline(embeddings, max_speakers=settings.SPEAKER_MAX, windows=windows)

    # 同一 VAD 段出现不同标签时，用段内真实音频复核截短的尾窗。
    # 只替换声学特征，投票和声纹登记时长仍按原窗计算。
    retry = {}
    segment_labels = set()
    for i, (start_ms, left, right) in enumerate(spans):
        if i and start_ms != spans[i - 1][0]:
            segment_labels.clear()
        segment_labels.add(labels[i])
        if right - left < win_ms and len(segment_labels) > 1:
            retry[i] = ((right - win_ms) / 1000, right / 1000)
    acoustic_windows = windows
    if retry:
        if cancelled and cancelled():
            return None
        embeddings[list(retry)] = engine.embed_windows(wav, list(retry.values()))
        if cancelled and cancelled():
            return None
        acoustic_windows = [retry.get(i, w) for i, w in enumerate(windows)]
        labels = cluster_offline(embeddings, max_speakers=settings.SPEAKER_MAX, windows=acoustic_windows)

    # 换人点的混合窗可能聚成第三人，往返换人时还可能重复出现。
    # 仅复核同一语音段内由两个不同说话人的相邻窗口完全覆盖的第三个标签。
    candidates, halves = [], []
    for i in range(1, len(spans) - 1):
        if len(set(labels[i - 1:i + 2])) != 3:
            continue
        start, left, right = spans[i]
        split = spans[i - 1][2]
        if (spans[i - 1][0] == start == spans[i + 1][0]
                and left < split == spans[i + 1][1] < right):
            candidates.append(i)
            halves.extend([(left / 1000, split / 1000), (split / 1000, right / 1000)])
    if candidates:
        if cancelled and cancelled():
            return None
        parts = engine.embed_windows(wav, halves)
        if cancelled and cancelled():
            return None
        mixed = set()
        for i, first, last in zip(candidates, parts[::2], parts[1::2]):
            prev, center, following = embeddings[i - 1:i + 2]
            if (first @ prev >= AHC_SIM_THR > first @ following and first @ prev > first @ center
                    and last @ following >= AHC_SIM_THR > last @ prev and last @ following > last @ center):
                mixed.add(i)
        # 相邻候选依赖彼此覆盖，不能同时排除。
        drop = {i for i in mixed if i - 1 not in mixed and i + 1 not in mixed}
        if drop:
            keep = [i for i in range(len(windows)) if i not in drop]
            windows = [windows[i] for i in keep]
            embeddings = embeddings[keep]
            # 混合窗会改变簇间平均相似度，仅重排旧标签无法恢复原本同一人的两轮发言。
            labels = cluster_offline(embeddings, max_speakers=settings.SPEAKER_MAX,
                                     windows=[acoustic_windows[i] for i in keep])
    return DiarizationResult(windows, labels, embeddings)


def label_speakers(diar, segments, service, opts, warnings, cancelled, *, engine, wav_path, max_speakers):
    """按最终句子投票。声纹库失败保留匿名标签，未命中不视为失败。"""
    if len(segments) >= 2 and not (cancelled and cancelled()):
        previous, last = segments[-2:]
        if previous.get("words") and last.get("words") and has_sentence_punctuation(previous["text"]):
            def embed_tail(windows):
                offset = windows[0][0]
                stop = max(e for _, e in windows)
                wav, _ = sf.read(wav_path, start=round(offset * 16000), stop=round(stop * 16000), dtype="float32")
                return engine.embed_windows(wav, [(round(s - offset, 3), round(e - offset, 3))
                                                  for s, e in windows])

            try:
                diar = diar.refine_tail(previous["end"], last["start"], last["end"], embed_tail,
                                        max_speakers, cancelled)
            except Exception as exc:
                logger.warning("末句声纹复核失败，保留原标签: %s", exc)
    for seg in segments:
        if cancelled and cancelled():
            return diar.labels_in_order
        label = diar.label_for(seg["start"], seg["end"], require_single=not seg.get("words"))
        if label is not None:
            seg["speaker"] = label
        else:
            # 块级标签只供分句参考，不能让静音间隙中的句子继承相邻语音的标签。
            seg.pop("speaker", None)
    # 按说话人切块时，某一轮可能未识别到正文，即使其余段都有标签也要提示。
    if set(diar.labels_in_order) - {seg.get("speaker") for seg in segments if seg["text"] != "[识别失败]"}:
        warnings.append("diarize")
    if service is None:
        return diar.labels_in_order
    failed = []
    try:
        mapping = service.map_and_enroll_clusters(
            diar.clusters, failed_labels=failed, id_threshold=opts.get("speaker_id_threshold"),
            id_margin=opts.get("speaker_id_margin"), cancelled=cancelled)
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
