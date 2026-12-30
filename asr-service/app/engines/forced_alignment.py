"""离线块级对齐以及词时间与最终文本的一致性检查。"""
import logging
import math
import threading
import unicodedata

import numpy as np
import soundfile as sf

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
            # Qwen 保留字母、数字和英文撇号。只还原词内标点和数学符号，不跨空白。
            index = text.find(token[0], cursor)
            if (index < 0 or not _separators(text[cursor:index])
                    or not all(c.isalnum() or c == "'" for c in token)):
                return None
            cursor = index + 1
            for char in token[1:]:
                while cursor < len(text) and text[cursor] != char:
                    c = text[cursor]
                    if c == "'" or not unicodedata.category(c).startswith(("P", "Sm")):
                        return None
                    cursor += 1
                if cursor == len(text):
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


def _can_clip_last_tick(aligner, audio, text, language, local, duration):
    step_ms = getattr(aligner.model, "timestamp_segment_time", None)
    if type(step_ms) not in (int, float) or not math.isfinite(step_ms) or step_ms <= 0:
        return False
    duration_ms = round(duration * 1000)
    tick = math.ceil(duration_ms / step_ms) * step_ms / 1000
    stop = local[-1]["end"]
    if stop == tick:
        return True
    if (not 0 <= local[-1]["start"] < duration or stop <= tick
            or stop != round(stop * 1000 / step_ms) * step_ms / 1000):
        return False

    # 末词跨过完整刻度时，仅为对齐器补一格静音。重试必须只修正末词终点。
    pcm, rate = audio if isinstance(audio, tuple) else sf.read(audio, dtype="float32")
    pad = round(rate * step_ms / 1000)
    if (rate != 16000 or pcm.ndim != 1 or round(len(pcm) * 1000 / rate) != duration_ms
            or pad <= 0 or len(pcm) + pad > MAX_ALIGNMENT_SECONDS * rate):
        return False
    retry = aligner.align((np.pad(pcm, (0, pad)), rate), text, language)
    return retry == [*local[:-1], dict(local[-1], end=tick)]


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
            boundary = round(end, 3)
            if (shifted and isinstance(aligner, ForcedAlignment)
                    and shifted[-1]["start"] < boundary < shifted[-1]["end"]
                    and _can_clip_last_tick(aligner, audio, text, language, local, end - start)):
                shifted[-1]["end"] = boundary
            return _verified_words(text, shifted, start, end)
        except Exception as exc:
            logger.warning("片段对齐失败，保留转写文本: %s", exc)
    return None
