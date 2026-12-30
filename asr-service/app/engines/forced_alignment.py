"""离线块级对齐以及词时间与最终文本的一致性检查。"""
import logging
import math
import threading
import unicodedata

from app.utils.language import to_engine_language

logger = logging.getLogger(__name__)
# 与 qwen_asr.inference.utils.MAX_FORCE_ALIGN_INPUT_SECONDS 一致。
MAX_ALIGNMENT_SECONDS = 180.0


class ForcedAlignment:
    def __init__(self, model, infer_lock=None):
        self.model = model
        self.infer_lock = infer_lock or threading.Lock()
        self.languages = model.get_supported_languages()

    @classmethod
    def load(cls, device):
        import torch
        from qwen_asr import Qwen3ForcedAligner
        from app import config as cfg
        from app.utils.model_manager import ensure_model

        source = cfg.MODEL_SOURCE if cfg.MODEL_SOURCE in cfg.MODEL_REPO_MAP else "modelscope"
        path = cfg.MODEL_LOCAL_MAP["aligner"]
        ensure_model(cfg.MODEL_REPO_MAP[source]["aligner"], path)
        dtype = torch.bfloat16 if device.startswith("cuda") else torch.float32
        return cls(Qwen3ForcedAligner.from_pretrained(path, dtype=dtype, device_map=device))

    @classmethod
    def attach(cls, asr, device):
        """主模型已就绪后再装配可选对齐器，失败时不重建 ASR 或 vLLM 进程。"""
        try:
            asr.forced_aligner = cls.load(device).model
        except Exception as exc:
            logger.warning("本地对齐器加载失败，降级为无词时间转写: %s", exc)
            return False
        return True

    def align(self, audio, text, language):
        language = to_engine_language(language)
        if not language or (self.languages and language.lower() not in self.languages):
            raise ValueError(f"对齐器不支持语种 {language}")
        with self.infer_lock:
            result, = self.model.align(audio=audio, text=text, language=language)
        return [{"text": w.text, "start": w.start_time, "end": w.end_time} for w in result.items]


def valid_words(text, words, start, end):
    """词须依次覆盖最终文本；允许模型略去词间空白和标点。"""
    return _verified_words(text, words, start, end) is not None


def _verified_words(text, words, start, end):
    verified = words
    cursor = 0
    previous = round(start, 3)
    for i, word in enumerate(words or ()):
        token = word["text"]
        if not token.strip() or not previous <= word["start"] <= word["end"] <= round(end, 3):
            return None
        index = text.find(token, cursor)
        if index < 0 or not _separators(text[cursor:index]):
            # 对齐器会省略词内连字符。还原原文跨度，后续分句才能按词定位。
            index = text.find(token[0], cursor)
            if index < 0 or not _separators(text[cursor:index]) or not token.isalnum():
                return None
            cursor = index + 1
            for char in token[1:]:
                if cursor < len(text) and text[cursor] in "-‐‑":
                    cursor += 1
                if not text.startswith(char, cursor):
                    return None
                cursor += 1
            if verified is words:
                verified = list(words)
            verified[i] = dict(word, text=text[index:cursor])
        else:
            cursor = index + len(token)
        previous = word["end"]
    return verified if words and _separators(text[cursor:]) else None


def _separators(text):
    return all(c.isspace() or unicodedata.category(c).startswith("P") for c in text)


def resolve_words(text, words, start, end, aligner, audio, language):
    verified = _verified_words(text, words, start, end)
    if verified:
        return verified
    language = to_engine_language(language)
    if aligner is not None and language and text.strip() and 0 < end - start <= MAX_ALIGNMENT_SECONDS:
        try:
            local = aligner.align(audio, text, language)
            shifted = [dict(w, start=round(w["start"] + start, 3),
                            end=round(w["end"] + start, 3)) for w in local]
            # 本地对齐器按片内刻度输出时间。仅截断跨过片尾的最后一个不完整刻度。
            boundary = round(end, 3)
            if (shifted and isinstance(aligner, ForcedAlignment)
                    and shifted[-1]["start"] < boundary < shifted[-1]["end"]):
                step_ms = getattr(aligner.model, "timestamp_segment_time", None)
                if type(step_ms) in (int, float) and math.isfinite(step_ms) and step_ms > 0:
                    duration_ms = round((end - start) * 1000)
                    if local[-1]["end"] == math.ceil(duration_ms / step_ms) * step_ms / 1000:
                        shifted[-1]["end"] = boundary
            return _verified_words(text, shifted, start, end)
        except Exception as exc:
            logger.warning("片段对齐失败，保留转写文本: %s", exc)
    return None
