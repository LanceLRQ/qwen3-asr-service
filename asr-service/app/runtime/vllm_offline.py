"""vLLM 模式离线转写处理器（Phase 1 + Phase 2 说话人）。

上传音频经 ffmpeg 转 16k → 可选说话人分离 → vLLM 逐块转写 → 按标点和换人分段
→ 可选声纹识别。输出与 standard /v2/asr 同形的 result。

设计要点（见 docs/plan/features/20260612_vllm_offline_asr/）：
- 不依赖 funasr：分段用模型原生标点 + 词级时间戳定位；说话人用 CAM++ + scipy/sklearn 聚类。
- 顶层不 import vllm/qwen_asr/torch（仅经传入的 engine/speaker_engine 间接调用），依赖中性，
  standard venv 可单测（mock 引擎）。切块也经 engine.split_chunks（qwen_asr 在引擎侧惰性 import）。
- 长音频按静音边界逐块转写：转写阶段(0.1→0.85)逐块报进度 + 块间查取消 + 压峰值显存；
  启用说话人分离时，先在不同说话人之间的停顿处切块，限制长段对齐漂移。
- 说话人滑窗与换人切点共用 Silero 人声区间，能量辅助合并短停顿和选择切点。
"""
import logging
from tempfile import TemporaryDirectory
import os
import re

import soundfile as sf

from app import config as cfg
from app.runtime.energy_vad import EnergyVAD
from app.engines.asr_result import TranscriptionError
from app.pipeline.offline_auxiliary import diarize_audio, finish_result, label_speakers, retry_prompt_echo
from app.pipeline.audio_preprocessor import convert_to_wav, get_audio_duration
from app.engines.forced_alignment import MAX_ALIGNMENT_SECONDS, resolve_words, valid_words
from app.pipeline.sentence_segmenter import (
    chunk_separator, has_sentence_punctuation, sentence_cuts, split_long_words, split_speaker_turns,
)
from app.utils.result_parser import extract_words
from app.utils.validation import recognition_context

logger = logging.getLogger(__name__)


def _has_speech(engine, blocks, cancelled):
    """只检查是否有人声，命中即停。保留原音频供切块、对齐和说话人分离。"""
    detect = engine.new_speech_detector()
    for block in blocks:
        if detect(block):
            return True
        if cancelled and cancelled():
            break
    return False


def run_vllm_offline(engine, audio_path, *, language=None, options=None, identify_speakers=False,
                     work_dir=None, settings=cfg, progress_callback=None, cancelled=None,
                     speaker_engine=None, speaker_service=None, energy_vad=None) -> dict:
    """执行一次离线转写，返回与 standard ASRPipeline.run 同形的 result dict。

    speaker_engine/speaker_service/energy_vad 为 Phase 2 说话人能力（均可缺省=未启用）：
    speaker_engine 在 → diarize；再有 speaker_service 且 identify_speakers → 声纹识别/自动登记。
    """
    opts = options or {}
    with_words = opts.get("with_words", True)
    max_segment = opts.get("max_segment")        # 秒；None → settings.MAX_SEGMENT_DURATION
    diarize = opts.get("diarize", True)
    speaker_enabled = speaker_engine is not None
    spk_id_ready = speaker_service is not None and speaker_enabled and diarize
    warnings = ["scene_preset"] if opts.get("scene_preset") else []

    with TemporaryDirectory(dir=work_dir) as workspace:
        if progress_callback:
            progress_callback(0.05)
        wav_path = os.path.join(workspace, "input.wav")
        convert_to_wav(audio_path, wav_path)

        duration = get_audio_duration(wav_path)
        if duration < settings.MIN_AUDIO_DURATION:
            raise ValueError(f"音频过短（{duration:.1f}s），最短要求 {settings.MIN_AUDIO_DURATION}s")
        if duration > settings.MAX_AUDIO_DURATION:
            raise ValueError(f"音频过长（{duration:.0f}s），最大支持 {settings.MAX_AUDIO_DURATION}s")

        # 取消：转写前检查（worker 据 cancel_event 定终态）
        if cancelled and cancelled():
            return _result([], "", language, engine, warnings)

        if progress_callback:
            progress_callback(0.1)
        # 强制指定语言时，模型可能在纯噪声上生成正文。先按秒检查，避免启动说话人和对齐模型。
        with sf.SoundFile(wav_path) as source:
            speech = _has_speech(engine, source.blocks(blocksize=16000, dtype="float32"), cancelled)
        if cancelled and cancelled():
            return _result([], "", language, engine, warnings)
        want_words = with_words and engine.capabilities.word_timestamps
        diar = None
        cuts = []
        if speech and speaker_enabled and diarize:
            # 换人停顿中点切块，保留所有采样。词时间相对每轮音频对齐，避免跨轮漂移。
            diar, cuts = _diarize(engine, speaker_engine, energy_vad, wav_path, settings, cancelled)
            if cancelled and cancelled():
                return _result([], "", language, engine, warnings)
        # 长音频按静音切块逐块转写：转写阶段 0.1→0.85 逐块报进度 + 块间查取消 + 压峰值显存
        transcribed = _transcribe_progressive(
            engine, wav_path, duration, language, want_words, progress_callback, cancelled, settings, cuts,
            opts, warnings,
        ) if speech else []
        if transcribed is None:                       # 转写途中取消
            return _result([], "", language, engine, warnings)
        transcribed = [c for c in transcribed if c["text"].strip()]
        failures = sum(c["text"] == "[识别失败]" for c in transcribed)
        if failures:
            if failures == len(transcribed):
                raise TranscriptionError("本地识别失败，未获得有效转写")
            warnings.append("asr")
        if not language:
            language = next((c["language"] for c in transcribed if c["language"]), None)
        if transcribed and opts.get("with_punc") is False:
            warnings.append("with_punc")  # 原生标点不可关闭
        if opts.get("with_punc") is True and any(
                c["text"] != "[识别失败]" and not has_sentence_punctuation(c["text"]) for c in transcribed):
            warnings.append("with_punc")
        if transcribed:
            transcribed[0]["text"] = transcribed[0]["text"].lstrip()
            transcribed[-1]["text"] = transcribed[-1]["text"].rstrip()
        for left, right in zip(transcribed, transcribed[1:]):
            separator = chunk_separator(left["text"], right["text"])
            if cuts and left["text"].endswith((".", "?", "!")) and re.match(r"[A-Za-z0-9]", right["text"]):
                separator = " "
            right["text"] = separator + right["text"]
        full_text = "".join(chunk["text"] for chunk in transcribed if chunk["text"] != "[识别失败]")
        if failures or ((want_words or diar is not None) and any(not c["words"] for c in transcribed)):
            segments = []
            for c in transcribed:
                if c["words"]:
                    segments.extend(_segment(c["text"], c["words"], duration, max_segment, settings))
                else:
                    segments.append({"start": round(c["start"], 3), "end": round(c["end"], 3),
                                     "text": c["text"]})
        else:
            words = [w for c in transcribed for w in c["words"] or ()]
            segments = _segment(full_text, words, duration, max_segment, settings)

        speakers = None
        if diar is not None and segments and not (cancelled and cancelled()):
            if progress_callback:
                progress_callback(0.9)
            if want_words and len(diar.labels_in_order) > 1:
                segments = list(split_speaker_turns(segments, diar))
            if not (cancelled and cancelled()):
                service = speaker_service if identify_speakers else None
                speakers = label_speakers(diar, segments, service, opts, warnings, cancelled,
                                          engine=speaker_engine, wav_path=wav_path, max_speakers=settings.SPEAKER_MAX)
            if progress_callback:
                progress_callback(0.95)
        if progress_callback:
            progress_callback(1.0)
        result = _result(segments, full_text, language, engine, warnings, speakers=speakers)
        return finish_result(result, opts, warnings, speaker_enabled=speaker_enabled,
                             identify_speakers=identify_speakers, id_enabled=spk_id_ready)


def _diarize(engine, speaker, vad, wav_path, settings, cancelled):
    try:
        vad = vad or EnergyVAD(energy_floor_dbfs=settings.VLLM_ENERGY_FLOOR_DBFS)
        spans, cuts_ms = vad.speaker_spans(wav_path, engine.speech_spans, settings.VAD_MAX_SILENCE, cancelled)
        if not spans or (cancelled and cancelled()):
            return None, []
        diar = diarize_audio(speaker, wav_path, spans, settings, cancelled)
        if diar is None or (cancelled and cancelled()) or len(diar.labels_in_order) < 2:
            return diar, []
        labels = [diar.label_for(start / 1000, end / 1000) for start, end in spans]
        cuts = [cut / 1000 for i, cut in enumerate(cuts_ms)
                if spans[i][1] < spans[i + 1][0] and labels[i] and labels[i + 1] and labels[i] != labels[i + 1]]
        return diar, cuts
    except Exception:
        logger.warning("说话人分离失败，保留转写")
    return None, []


_PROGRESS_TRANSCRIBE_LO = 0.1
_PROGRESS_TRANSCRIBE_HI = 0.85


def _transcribe_progressive(engine, wav_path, duration, language, want_words,
                            progress_callback, cancelled, settings, cuts, opts, warnings):
    """长音频按静音切块逐块转写，转写阶段 0.1→0.85 逐块报进度、块间查取消。

    返回带绝对时间的识别块，途中取消返回 None。换人切点以秒计，超长轮次仍按
    engine.split_chunks 切分。词时间戳按块 offset 归到绝对时间。
    """
    chunk_sec = float(settings.VLLM_OFFLINE_CHUNK_SEC)
    wav, sr = sf.read(wav_path, dtype="float32")
    if wav.ndim > 1:                                  # 兜底：多声道取均值（阶段0已单声道）
        wav = wav.mean(axis=1)

    if want_words:
        chunk_sec = min(chunk_sec, MAX_ALIGNMENT_SECONDS)
    chunks = []
    boundaries = [0, *(round(t * sr) for t in cuts), len(wav)]
    for start, end in zip(boundaries, boundaries[1:]):
        turn = wav[start:end]
        turn_duration = len(turn) / sr if cuts else duration
        if turn_duration <= chunk_sec:
            chunks.append((turn, start / sr))
            continue
        parts = engine.split_chunks(turn, sr, chunk_sec)
        if not parts:
            size = int(chunk_sec * sr)
            parts = [(turn[i:i + size], i / sr) for i in range(0, len(turn), size)]
        chunks.extend((part, start / sr + offset) for part, offset in parts)

    total = len(chunks)
    span = _PROGRESS_TRANSCRIBE_HI - _PROGRESS_TRANSCRIBE_LO
    context = recognition_context(opts)
    prompt = {"context": context} if context else {}
    transcribed = []
    for i, (cwav, offset) in enumerate(chunks):
        if cancelled and cancelled():
            return None
        progress = round(_PROGRESS_TRANSCRIBE_LO + span * (i + 1) / total, 3)
        if total > 1:
            speech = _has_speech(engine, (cwav[j:j + sr] for j in range(0, len(cwav), sr)), cancelled)
            if cancelled and cancelled():
                return None
            if not speech:
                if progress_callback:
                    progress_callback(progress)
                continue
        audio = (cwav, sr)
        timed = want_words
        try:
            results = engine.transcribe(audio, language=language, with_words=timed, chunk_id=str(i), **prompt)
        except Exception:
            if cancelled and cancelled():
                return None
            if not want_words:
                raise
            logger.warning("含时间戳的转写失败，尝试仅转写")
            timed = False
            results = engine.transcribe(audio, language=language, with_words=False, chunk_id=str(i), **prompt)
        if cancelled and cancelled():
            return None
        if context:
            replacement = retry_prompt_echo(
                results.text, len(cwav) / sr, opts, warnings,
                lambda: engine.transcribe(audio, language=language, with_words=timed, chunk_id=str(i)))
            if replacement is not None:
                results = replacement
                if cancelled and cancelled():
                    return None
        text = results.text
        next_offset = chunks[i + 1][1] if i + 1 < total else len(wav) / sr
        end = min(float(offset) + len(cwav) / sr, next_offset, duration)
        words = None
        if want_words and text != "[识别失败]":
            words = resolve_words(text, extract_words(results, float(offset)), float(offset),
                                  end, getattr(engine, "aligner", None), audio, results.language or language)
        transcribed.append({"text": text, "start": float(offset), "end": end,
                            "words": words, "language": results.language})
        if progress_callback:
            progress_callback(progress)
    return transcribed


_DURATION_CLAMP_FACTOR = 2.0           # 段时长超 max_seg×此值视为对齐器跨块损坏 → 钳制


def _segment(full_text: str, words, duration: float, max_segment, settings=cfg) -> list:
    """标点优先分段：用 full_text 原生句末标点切句，词时间戳仅用于定位 start/end。

    默认（max_segment 缺省）只按标点/词间隙分句，不按时长二次切——句子边界与处理切块
    时长解耦。仅当显式给定 max_segment 时，超长句才按逗号和词边界细切，
    并对跨块损坏的时间戳钳制（min/max + 钳制，免疫对齐器伪间隙/时间戳回退）。

    段文本取自 full_text 切片（非词拼接）→ 保留模型原生标点、concat(segments)==full_text。
    无词级时间戳则整文单段；无句末标点（罕见短句/非中文）退化为词间隙分段。
    """
    if not full_text:
        return []
    if not words:
        return [{"start": 0.0, "end": round(float(duration), 3), "text": full_text}]

    positions = _word_positions(full_text, words)        # 每词在 full_text 的起始下标（同序）
    # max_segment 缺省 → None：默认只按标点/词间隙分句，不按时长二次切，也不钳制句长。
    # 仅当调用方显式给定 max_segment 时，超长句才按逗号和词边界细切并对损坏时间戳钳制。
    max_seg = float(max_segment) if max_segment else None

    # 句点可能在已对齐的词内（如文件扩展名），切点必须落在词边界或词间。
    cuts = []
    i = 0
    for cut in sentence_cuts(full_text):
        while i < len(words) and positions[i] + len(words[i]["text"]) <= cut:
            i += 1
        if i == len(words) or cut <= positions[i]:
            cuts.append(cut)
    if not cuts:
        return _clamp_segments(
            _segment_by_word_gap(full_text, words, positions, max_seg, settings), duration)

    segments = []
    for c0, c1 in _spans(0, len(full_text), cuts):
        text = full_text[c0:c1]
        sw = [w for i, w in enumerate(words) if c0 <= positions[i] < c1]
        if not sw:                                       # 纯标点/空片段 → 文本并入前段
            if segments:
                segments[-1]["text"] += text
            continue
        if not segments:
            text = full_text[:c1]  # 首个有词片段同时保留开头的标点和空白
        start = min(w["start"] for w in sw)
        end = max(w["end"] for w in sw)                  # min/max 保证 end>=start
        if max_seg and end - start > max_seg:
            if valid_words(text, sw, start, end):
                segments.extend(split_long_words(text, sw, max_seg))
                continue
            if end - start > max_seg * _DURATION_CLAMP_FACTOR:
                end = start + max_seg                    # 仅损坏的时间戳才钳制为近似时长
        segments.append({"start": round(start, 3), "end": round(end, 3),
                         "text": text, "words": list(sw)})
    segments = _clamp_segments(segments, duration)
    return segments or [{"start": 0.0, "end": round(float(duration), 3), "text": full_text}]


def _clamp_segments(segments: list, duration: float) -> list:
    """物理 sanity 上限：段 end 不超过整段时长、start 落在 [0, end]。

    与"是否按时长切句"解耦——即使 max_segment 缺省也生效，钳制对齐器损坏/回退的时间戳
    （如某词 end 远超真实音频时长），避免段落跨度跑飞。
    """
    d = round(float(duration), 3)
    for s in segments:
        s["end"] = min(round(float(s["end"]), 3), d)
        s["start"] = max(0.0, min(round(float(s["start"]), 3), s["end"]))
    return segments


def _spans(lo: int, hi: int, cut_ends: list) -> list:
    """按升序切点（段结束位）把 [lo, hi) 切成平铺片段 [(s,e), ...]。"""
    spans, s = [], lo
    for c in cut_ends:
        if s < c <= hi:
            spans.append((s, c))
            s = c
    if s < hi:
        spans.append((s, hi))
    return spans


def _segment_by_word_gap(full_text: str, words: list, positions: list, max_seg: float, settings) -> list:
    """退化路径（full_text 无句末标点，罕见）：按词间隙/回退/段长分段，段文本取 full_text 切片。"""
    gap = settings.VLLM_SEGMENT_GAP_MS / 1000.0
    groups, cur = [], []
    for w in words:
        if cur:
            prev = cur[-1]
            if (w["start"] - prev["end"]) > gap or w["start"] < prev["end"] \
                    or (max_seg and (w["end"] - cur[0]["start"]) > max_seg):
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    first_idx, gi = [], 0
    for g in groups:
        first_idx.append(gi)
        gi += len(g)
    segments = []
    for k, g in enumerate(groups):
        t0 = 0 if k == 0 else positions[first_idx[k]]
        t1 = positions[first_idx[k + 1]] if k + 1 < len(groups) else len(full_text)
        end = max(g[0]["start"], g[-1]["end"])
        segments.append({"start": round(g[0]["start"], 3), "end": round(end, 3),
                         "text": full_text[t0:t1], "words": list(g)})
    return segments


def _word_positions(full_text: str, words: list) -> list:
    """每词在 full_text 中的起始下标（贪心游标推进）；匹配不到时以游标兜底，不抛错。"""
    positions, cursor = [], 0
    for w in words:
        t = w.get("text", "")
        idx = full_text.find(t, cursor) if t else -1
        if idx < 0:
            idx = cursor                                 # 对齐文本与模型文本不符 → 兜底
        positions.append(idx)
        cursor = idx + len(t)
    return positions


def _result(segments, full_text, language, engine, warnings, speakers=None) -> dict:
    result = {
        "segments": segments,
        "full_text": full_text,
        "language": language,
        "align_enabled": engine.capabilities.word_timestamps,
        # vLLM 标点由模型原生提供（表示能力，不保证每块都有）；非 CT-Transformer 且不可单独关闭，
        # with_punc=false 时进 warnings 表达"无法关闭"。与 standard 的 bool 类型对齐。
        "punc_enabled": True,
    }
    if speakers is not None:
        result["speakers"] = speakers
    if warnings:
        result["warnings"] = warnings
    return result
