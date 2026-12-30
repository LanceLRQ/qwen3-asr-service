"""只核对 v2 离线结果的完整性，不要求不同录音识别出特定字词。"""
import unicodedata

from app.engines.forced_alignment import valid_words


def _content(text):
    return "".join(c for c in text if not c.isspace() and not unicodedata.category(c).startswith("P"))


def inspect_result(sample: dict, result: dict, *, words: bool, diarize: bool) -> list[str]:
    segments = result["segments"]
    text = result["full_text"]
    warnings = result.get("warnings", [])
    if not isinstance(segments, list) or not isinstance(text, str):
        raise ValueError("离线结果字段类型错误")
    if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
        raise ValueError("warnings 必须是字符串数组")
    issues = []
    if len(warnings) != len(set(warnings)):
        issues.append("warnings 包含重复提示")
    speech = [s for s in segments if s["text"] != "[识别失败]"]
    if "asr" in warnings or len(speech) != len(segments):
        issues.append("存在识别失败的音频块")
    s7 = sample["source"] == "s7"
    if s7 and sample["id"] in ("silence", "noise"):
        if text.strip() or segments:
            issues.append("静音或纯噪声产生正文或分段")
    elif not _content(text) or not speech:
        issues.append("有声录音缺少正文或分段")
    if _content(text) != _content("".join(s["text"] for s in speech)):
        issues.append("分段文字与全文不一致")

    previous = 0
    labels = set()
    for i, segment in enumerate(segments, 1):
        start, end = segment["start"], segment["end"]
        if not previous <= start <= end <= round(sample["seconds"], 3):
            issues.append(f"第 {i} 段时间倒退或越界")
        previous = end
        if segment["text"] == "[识别失败]":
            continue
        if "words" in segment:
            if not words:
                issues.append(f"第 {i} 段关闭词时间仍返回 words")
            elif not valid_words(segment["text"], segment["words"], start, end):
                issues.append(f"第 {i} 段词时间或文字覆盖异常")
        elif words and "with_words" not in warnings and _content(segment["text"]):
            issues.append(f"第 {i} 段缺少词时间且未提示")
        if segment.get("speaker"):
            labels.add(segment["speaker"])
        elif diarize and start < end and "diarize" not in warnings:
            issues.append(f"第 {i} 段缺少说话人且未提示")
    if not diarize and (labels or "speakers" in result):
        issues.append("关闭分离仍返回说话人")
    if diarize:
        speakers = set(result.get("speakers", []))
        if labels - speakers or (speakers - labels and "diarize" not in warnings):
            issues.append("说话人列表与分段标签不一致")
        if s7 and sample["id"] in ("dialogue", "long", "zh-dialogue", "zh-long") and len(labels) < 2:
            issues.append("已知双人录音未分出两人")
    return issues
