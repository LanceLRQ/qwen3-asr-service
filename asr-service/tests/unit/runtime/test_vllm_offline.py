"""vLLM 离线处理器单元测试（mock engine，不依赖 vLLM/GPU/ffmpeg）。

覆盖：词间隙分段 / 整文兜底 / max_segment 二次切 / warnings 生成 / run_vllm_offline
端到端（result schema 同 standard、progress、cancelled 早退、with_words 透传）。
dependency-neutral：standard venv 即可运行。
"""

import numpy as np
import pytest

from app.engines.asr_result import ASRResult, BackendCapabilities, WordTime
from app.runtime import vllm_offline as vo
from app.runtime.energy_vad import EnergyVAD
from app import config as cfg


class _Engine:
    """最小 mock 引擎：align_enabled + split_chunks（等分）+ transcribe 记录调用并回放结果。

    chunk_results 给定则按其数量切块、逐块回放对应结果（验证逐块转写/进度/合并）；
    否则每次 transcribe 回放同一 result（单块/短音频路径）。
    """

    def __init__(self, align=True, result=None, chunk_results=None):
        self._align = align
        self._result = result or ASRResult("")
        self._chunk_results = chunk_results
        self._n_chunks = len(chunk_results) if chunk_results else 1
        self.transcribe_calls = []

    @property
    def capabilities(self):
        return BackendCapabilities(word_timestamps=self._align)

    def new_speech_detector(self):
        return lambda samples: True

    def speech_spans(self, wav, **kwargs):
        return [(0, len(wav) // 16)]

    def split_chunks(self, wav, sr, chunk_sec):
        n = self._n_chunks
        L = max(1, len(wav) // n)
        return [(wav[i * L:(i + 1) * L] if i < n - 1 else wav[i * L:], round(i * L / sr, 3))
                for i in range(n)]

    def transcribe(self, audio, language=None, with_words=False, *, chunk_id=None):
        self.transcribe_calls.append((audio, language, with_words))
        if self._chunk_results is not None:
            return self._chunk_results[len(self.transcribe_calls) - 1]
        return self._result


def _trans(text, items=None):
    return ASRResult(text, "Chinese", tuple(WordTime(*word) for word in items) if items else None)


# ── _segment ──────────────────────────────────────────────
def test_segment_by_sentence():
    """标点优先（主路径）：按句末标点 。！？ 切句，段文本含标点、精确平铺。"""
    full = "哎呦。王处？辛苦！"
    words = [
        {"text": "哎", "start": 0.0, "end": 0.2}, {"text": "呦", "start": 0.2, "end": 0.4},
        {"text": "王", "start": 1.0, "end": 1.2}, {"text": "处", "start": 1.2, "end": 1.4},
        {"text": "辛", "start": 2.0, "end": 2.2}, {"text": "苦", "start": 2.2, "end": 2.4},
    ]
    segs = vo._segment(full, words, 3.0, None)
    assert [s["text"] for s in segs] == ["哎呦。", "王处？", "辛苦！"]
    assert "".join(s["text"] for s in segs) == full
    assert segs[0]["start"] == 0.0 and segs[0]["end"] == 0.4 and len(segs[0]["words"]) == 2


def test_segment_word_gap_fallback():
    """无句末标点（罕见）→ 退化为词间隙分段（间隙 0.8s > 0.5 断段）。"""
    words = [
        {"text": "你", "start": 0.0, "end": 0.2},
        {"text": "好", "start": 0.25, "end": 0.4},   # 间隙 0.05s → 同段
        {"text": "世", "start": 1.2, "end": 1.4},     # 间隙 0.8s > 0.5 → 新段
        {"text": "界", "start": 1.45, "end": 1.6},
    ]
    segs = vo._segment("你好世界", words, 2.0, None)
    assert [s["text"] for s in segs] == ["你好", "世界"]
    assert segs[0]["start"] == 0.0 and segs[0]["end"] == 0.4 and len(segs[0]["words"]) == 2


def test_segment_whole_text_fallback():
    assert vo._segment("整段", None, 3.0, None) == [{"start": 0.0, "end": 3.0, "text": "整段"}]


def test_segment_empty_text():
    assert vo._segment("", None, 1.0, None) == []


def test_segment_clamps_corrupt_timestamp_by_default():
    # 修复 #3：max_segment 缺省时仍把损坏的词级 end 钳制到整段时长（不再跑飞到 999s）
    words = [{"text": "你", "start": 0.0, "end": 0.2}, {"text": "好", "start": 0.2, "end": 0.4},
             {"text": "世", "start": 0.4, "end": 0.6}, {"text": "界", "start": 0.6, "end": 999.0}]
    segs = vo._segment("你好世界。", words, 1.0, None)
    assert all(s["end"] <= 1.0 for s in segs)


def test_segment_max_segment_cap(monkeypatch):
    monkeypatch.setattr(cfg, "VLLM_SEGMENT_GAP_MS", 2000)   # 间隙阈值很大 → 不靠间隙断
    words = [{"text": str(i), "start": i * 0.3, "end": i * 0.3 + 0.2} for i in range(10)]  # 跨度 ~2.9s
    segs = vo._segment("0123456789", words, 3.0, 1.0)        # max_segment=1s 强制二次切
    assert len(segs) >= 2
    assert all((s["end"] - s["start"]) <= 1.0 + 0.3 for s in segs)


def test_segment_preserves_punctuation():
    """段文本取自 full_text 切片 → 保留模型原生标点；逗号不单独成段（句级），精确平铺。"""
    full = "你好，世界。再见！"
    words = [
        {"text": "你", "start": 0.0, "end": 0.2},
        {"text": "好", "start": 0.25, "end": 0.4},
        {"text": "世", "start": 1.2, "end": 1.4},
        {"text": "界", "start": 1.45, "end": 1.6},
        {"text": "再", "start": 2.5, "end": 2.7},
        {"text": "见", "start": 2.75, "end": 2.9},
    ]
    segs = vo._segment(full, words, 3.0, None)
    assert "".join(s["text"] for s in segs) == full          # 精确平铺
    assert [s["text"] for s in segs] == ["你好，世界。", "再见！"]   # 句级：逗号不断


def test_segment_long_sentence_comma_subsplit():
    """超 max_segment 的长句在逗号处二次切。"""
    full = "甲，乙，丙。"
    words = [
        {"text": "甲", "start": 0.0, "end": 0.2},
        {"text": "乙", "start": 3.0, "end": 3.2},
        {"text": "丙", "start": 6.0, "end": 6.2},     # 整句跨度 6.2s > max_segment=5 → 按逗号切
    ]
    segs = vo._segment(full, words, 7.0, 5)
    assert "".join(s["text"] for s in segs) == full
    assert [s["text"] for s in segs] == ["甲，", "乙，", "丙。"]


def test_segment_clamps_corrupt_duration():
    """对齐器时间戳回退/过摊致段跨度异常 → end 钳制、无负时长、文本仍完整。"""
    full = "前后。"                                    # 单句，含句末标点
    words = [
        {"text": "前", "start": 100.0, "end": 100.2},
        {"text": "后", "start": 60.0, "end": 60.2},    # 回退：min/max 跨度 40.2s
    ]
    segs = vo._segment(full, words, 200.0, 5)
    assert len(segs) == 1
    assert segs[0]["text"] == "前后。"
    assert segs[0]["end"] >= segs[0]["start"]            # 无负时长
    assert segs[0]["end"] - segs[0]["start"] <= 5 + 0.01  # 钳制到 max_segment


# ── 原生结果提示 ──────────────────────────────────────────────
def test_warnings_all(patched):
    result = vo.run_vllm_offline(
        _Engine(align=False, result=_trans("有声。")), "/x.wav",
        options={"with_punc": False, "with_words": True, "diarize": True, "speaker_id_threshold": 0.5,
                 "scene_preset": "balanced", "return_speaker_id": True},
        identify_speakers=True)
    assert set(result["warnings"]) == {"with_punc", "with_words", "diarize", "identify_speakers",
                                      "speaker_id_threshold/margin", "scene_preset", "return_speaker_id"}


def test_warnings_clean_when_align_on(patched):
    engine = _Engine(result=_trans("有声。", [("有声", 0, 0.4)]))
    assert "warnings" not in vo.run_vllm_offline(engine, "/x.wav", options={"with_words": True})


@pytest.mark.parametrize("identify", [False, True])
def test_warnings_with_speaker_but_no_db(patched_spk, identify):
    opts = {"diarize": True}
    if identify:
        opts["speaker_id_threshold"] = 0.5
    result = vo.run_vllm_offline(
        _Engine(align=False, result=_trans("有声。")), "/x.wav", options=opts,
        identify_speakers=identify, speaker_engine=_SpeakerEngine(), energy_vad=EnergyVAD())
    assert result.get("warnings", []) == (["identify_speakers", "speaker_id_threshold/margin"] if identify else [])


# ── 说话人分离 / 识别（Phase 2，mock 引擎/服务，复用真实 speaker_cluster）──
class _SpeakerEngine:
    """mock CAM++：所有窗回放同一归一化向量 → cluster_offline 归为单簇 A。"""
    EMB_DIM = 192

    def embed_windows(self, wav, windows):
        v = np.zeros((len(windows), self.EMB_DIM), dtype=np.float32)
        v[:, 0] = 1.0
        return v


class _SpeakerService:
    def __init__(self):
        self.calls = []

    def map_and_enroll_clusters(self, clusters, *, id_threshold=None, id_margin=None,
                                failed_labels=None, cancelled=None):
        self.calls.append((clusters, id_threshold, id_margin))
        return [{"label": "A", "speaker_id": "sp1", "name": "张三", "score": 0.9}]


@pytest.fixture
def patched_spk(monkeypatch, tmp_path):
    """写真实 5s 静音 wav（_diarize 需 sf.read 真文件）；embed_windows 已 mock 不读内容。"""
    import soundfile as sf
    monkeypatch.setattr(vo, "convert_to_wav",
                        lambda i, o: sf.write(o, np.zeros(16000 * 5, dtype="float32"), 16000))
    monkeypatch.setattr(vo, "get_audio_duration", lambda p: 5.0)
    return monkeypatch


def _spk_trans():
    return _trans("你好。世界。",
                   [("你", 0.0, 0.2), ("好", 0.25, 0.4), ("世", 1.2, 1.4), ("界", 1.45, 1.6)])


def test_run_with_diarization(patched_spk):
    """speaker_engine 在 + diarize → 每段叠加 speaker，result.speakers=['A']，无 diarize 软提示。"""
    eng = _Engine(align=True, result=_spk_trans())
    task = {"audio_path": "/x.wav", "options": {"diarize": True}}
    r = vo.run_vllm_offline(eng, **task, speaker_engine=_SpeakerEngine(), energy_vad=EnergyVAD())

    assert r["speakers"] == ["A"]
    assert len(r["segments"]) == 2
    assert all(s.get("speaker") == "A" for s in r["segments"])
    assert "diarize" not in r.get("warnings", [])


class _TwoVoices:
    def embed_windows(self, wav, windows):
        # 0–2 秒和 4 秒以后是 A，中间是 B。
        return np.array([[0., 1.] if 2 <= a < 4 else [1., 0.] for a, b in windows])


def test_loud_background_does_not_enroll_another_speaker(patched_spk):
    import soundfile as sf

    noise = np.random.default_rng(11).normal(0, .1, 80000)
    patched_spk.setattr(vo, "convert_to_wav", lambda i, o: sf.write(o, noise, 16000))
    engine = _Engine(result=_trans("好。", [("好", .6, 1.)]))
    engine.speech_spans = lambda wav, **kw: [(250, 1750)]
    service = _SpeakerService()
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=_TwoVoices(), energy_vad=EnergyVAD(),
                                 speaker_service=service, identify_speakers=True)
    assert [c["dur_sec"] for c in service.calls[0][0]] == [1.5]
    assert result["segments"][0]["speaker"] == "A" and "warnings" not in result


def test_quiet_syllable_between_voices_is_transcribed_once(patched_spk):
    import soundfile as sf

    wav = np.full(80000, .1)
    wav[1700 * 16:2300 * 16] = .001
    patched_spk.setattr(vo, "convert_to_wav", lambda i, o: sf.write(o, wav, 16000))
    engine = _Engine(result=_trans("慢说。", [("慢", 1.8, 2.2), ("说", 3.4, 3.8)]))
    engine.speech_spans = lambda wav, **kw: [(0, 5000)]
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=_TwoVoices(), energy_vad=EnergyVAD())
    assert result["full_text"] == "慢说。"
    assert [len(audio[0]) for audio, _, _ in engine.transcribe_calls] == [len(wav)]
    assert [s["speaker"] for s in result["segments"]] == ["A", "B"]
    assert [w["text"] for s in result["segments"] for w in s["words"]] == ["慢", "说"]


@pytest.mark.parametrize("gap, background, lengths", [
    (600, .1, [80000]), (600, 0., [32160, 47840]), (1000, .1, [32160, 47840])])
def test_repeated_words_across_speaker_pauses(patched_spk, gap, background, lengths):
    import soundfile as sf

    left, right = 2010 - gap // 2, 2010 + gap // 2
    wav = np.full(80000, .1)
    wav[left * 16:right * 16] = background
    patched_spk.setattr(vo, "convert_to_wav", lambda i, o: sf.write(o, wav, 16000))

    class RepeatedWord(_Engine):
        def transcribe(self, audio, *args, **kwargs):
            self._result = _trans("对。对。" if len(audio[0]) == len(wav) else "对。")
            return super().transcribe(audio, *args, **kwargs)

    engine = RepeatedWord(align=False)
    engine.speech_spans = lambda wav, **kw: [(0, left), (right, 3600)]
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=_TwoVoices(), energy_vad=EnergyVAD())
    assert result["full_text"] == "对。对。"
    assert [len(audio[0]) for audio, _, _ in engine.transcribe_calls] == lengths
    if len(lengths) == 2:
        assert [s["speaker"] for s in result["segments"]] == ["A", "B"]


@pytest.mark.parametrize("left, right, cut_ms", [
    (1700, 2400, 2100), (2100, 2500, 2300), (2200, 2600, 2400), (1500, 2040, 1770)])
def test_keep_energy_midpoint_only_inside_speech_pause(patched_spk, left, right, cut_ms):
    import soundfile as sf

    wav = np.full(80000, .1)
    wav[1800 * 16:2400 * 16] = 0  # 能量停顿中点 2100 ms
    patched_spk.setattr(vo, "convert_to_wav", lambda i, o: sf.write(o, wav, 16000))
    engine = _Engine(align=False, chunk_results=[_trans("请说。"), _trans("好的。")])
    engine.speech_spans = lambda wav, **kw: [(0, left), (right, 3600)]
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=_TwoVoices(), energy_vad=EnergyVAD())
    assert [s["speaker"] for s in result["segments"]] == ["A", "B"]
    assert [len(audio[0]) for audio, _, _ in engine.transcribe_calls] == [cut_ms * 16, len(wav) - cut_ms * 16]


def test_short_speech_without_voice_windows_keeps_text_but_skips_enrollment(patched_spk):
    engine = _Engine(align=False, result=_trans("嗯。"))
    engine.speech_spans = lambda wav, **kw: []
    service = _SpeakerService()
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=_SpeakerEngine(), energy_vad=EnergyVAD(),
                                 speaker_service=service, identify_speakers=True)
    assert result["full_text"] == "嗯。" and not service.calls
    assert "speakers" not in result and "diarize" in result["warnings"]


def test_timed_turns_align_locally_and_keep_absolute_word_times(patched_spk):
    from unittest.mock import Mock

    class RepeatedSpeech(_Engine):
        def transcribe(self, audio, language=None, with_words=False, *, chunk_id=None):
            # 整段对齐时中间一句落入静音，末词时间塌缩。逐轮对齐时以各次输入的起点计时。
            if len(audio[0]) == 5 * audio[1]:
                return _trans("Hi. Yes. Hi.", [("Hi", .1, .5), ("Yes", 1.8, 2.), ("Hi", 2., 2.)])
            return super().transcribe(audio, language, with_words, chunk_id=chunk_id)

    engine = RepeatedSpeech(chunk_results=[
        _trans("Hi.", [("Hi", .1, .5)]), _trans("Yes.", [("Yes", .4, .9)]),
        _trans("Hi.", [("Hi", .5, .9)])])
    engine.speech_spans = Mock(return_value=[(0, 1700), (2300, 3600), (4400, 5000)])
    result = vo.run_vllm_offline(engine, "/x.wav", options={"diarize": True, "with_words": True},
                                 speaker_engine=_TwoVoices(), energy_vad=EnergyVAD())
    segments = result["segments"]
    assert [s.get("speaker") for s in segments] == ["A", "B", "A"]
    assert [(s["start"], s["end"]) for s in segments] == [(.1, .5), (2.4, 2.9), (4.5, 4.9)]
    assert [w for s in segments for w in s["words"]] == [
        {"text": "Hi", "start": .1, "end": .5},
        {"text": "Yes", "start": 2.4, "end": 2.9},
        {"text": "Hi", "start": 4.5, "end": 4.9}]
    assert result["full_text"] == "".join(s["text"] for s in segments) == "Hi. Yes. Hi."
    assert "warnings" not in result
    engine.speech_spans.assert_called_once()


@pytest.mark.parametrize("first_text, opts", [("请说，", {}), ("请说", {"max_segment": 1})])
def test_timed_switch_inside_one_sentence_preserves_punctuation_and_identity(patched_spk, first_text, opts):
    # 没有足以切音频的停顿。两组词分别落在同一语音区间内的 A、B 窗口。
    engine = _Engine(result=_trans(first_text + "好的。", [
        ("请", .1, .3), ("说", .3, .6), ("好", 3.5, 3.7), ("的", 3.8, 4.)]))
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=_TwoVoices(), energy_vad=EnergyVAD(),
                                 speaker_service=_SpeakerService(), identify_speakers=True,
                                 options={"return_speaker_id": True, **opts})
    segments = result["segments"]
    assert [s["text"] for s in segments] == [first_text, "好的。"]
    first, second = segments
    assert first["speaker"] == "A" and first["speaker_name"] == "张三" and first["speaker_id"] == "sp1"
    assert second["speaker"] == "B" and "speaker_id" not in second and "speaker_name" not in second
    assert [(s["start"], s["end"]) for s in segments] == [(.1, .6), (3.5, 4.)]
    assert [[w["text"] for w in s["words"]] for s in segments] == [["请", "说"], ["好", "的"]]
    assert result["full_text"] == first_text + "好的。" and "warnings" not in result


@pytest.mark.parametrize("align, requested", [(True, False), (False, True), (False, None)])
def test_untimed_speaker_turns_use_audio_boundaries(patched_spk, align, requested):
    from unittest.mock import Mock

    eng = _Engine(align=align, chunk_results=[_trans("早"), _trans("安"), _trans("好")])
    eng.speech_spans = Mock(return_value=[(0, 700), (1100, 1700), (2300, 3600), (4400, 5000)])
    eng.aligner = Mock()
    opts = {"diarize": True}
    if requested is not None:
        opts["with_words"] = requested
    result = vo.run_vllm_offline(eng, "/x.wav", options=opts, speaker_engine=_TwoVoices(), energy_vad=EnergyVAD())

    assert result["full_text"] == "早安好"
    assert result["segments"] == [
        {"start": 0., "end": 2., "text": "早", "speaker": "A"},
        {"start": 2., "end": 4., "text": "安", "speaker": "B"},
        {"start": 4., "end": 5., "text": "好", "speaker": "A"},
    ]
    assert result["speakers"] == ["A", "B"]
    assert result.get("warnings", []) == (["with_words"] if requested else [])
    assert [(len(audio[0]), words) for audio, _, words in eng.transcribe_calls] == [
        (32000, False), (32000, False), (16000, False)]
    eng.aligner.align.assert_not_called()
    eng.speech_spans.assert_called_once()


@pytest.mark.parametrize("request_words", [False, True])
def test_unsplittable_mixed_speech_reports_degradation(patched_spk, request_words):
    # 一个连续语音区间内有两个人。关闭词时间或对齐失败时，不能整段冒认一人。
    eng = _Engine(result=_trans("甲乙。"))
    result = vo.run_vllm_offline(eng, "/x.wav", options={"with_words": request_words},
                                 speaker_engine=_TwoVoices(), energy_vad=EnergyVAD(),
                                 identify_speakers=True, speaker_service=_SpeakerService())
    assert result["segments"] == [{"start": 0., "end": 5., "text": "甲乙。"}]
    assert sorted(result["warnings"]) == ["diarize", "identify_speakers"] + (
        ["with_words"] if request_words else [])


def test_cancel_during_untimed_speaker_detection_skips_recognition(patched_spk):
    from unittest.mock import Mock

    eng = _Engine(align=False, result=_trans("不应产生"))
    eng.speech_spans = Mock(return_value=[(0, 2000), (3000, 5000)])
    speaker = Mock()
    result = vo.run_vllm_offline(eng, "/x.wav", speaker_engine=speaker, energy_vad=EnergyVAD(),
                                 cancelled=lambda: eng.speech_spans.called)
    assert not eng.transcribe_calls and not result["segments"]
    speaker.embed_windows.assert_not_called()


def test_untimed_speaker_chunks_keep_millisecond_precision(patched_spk):
    import soundfile as sf

    patched_spk.setattr(vo, "convert_to_wav", lambda i, o: sf.write(o, np.zeros(80004), 16000))
    patched_spk.setattr(vo, "get_audio_duration", lambda p: 5.00025)
    result = vo.run_vllm_offline(_Engine(align=False, result=_trans("你好。")), "/x.wav",
                                 speaker_engine=_SpeakerEngine(), energy_vad=EnergyVAD())
    assert result["segments"] == [{"start": 0., "end": 5., "text": "你好。", "speaker": "A"}]


@pytest.mark.parametrize("align", [True, False])
def test_missing_turn_cannot_silently_collapse_speakers(patched_spk, align):
    from unittest.mock import Mock

    eng = _Engine(align=align, chunk_results=[_trans("甲。", [("甲", .1, .6)]), _trans(""),
                                             _trans("丙。", [("丙", .5, .9)])])
    eng.speech_spans = Mock(return_value=[(0, 1700), (2300, 3600), (4400, 5000)])
    result = vo.run_vllm_offline(eng, "/x.wav", speaker_engine=_TwoVoices(), energy_vad=EnergyVAD())
    assert result["full_text"] == "甲。丙。"
    assert result["speakers"] == ["A", "B"]
    assert [seg["speaker"] for seg in result["segments"]] == ["A", "A"]
    assert result["warnings"] == ["diarize"]


def test_cancel_during_untimed_embedding_keeps_asr_and_enrollment_idle(patched_spk):
    from unittest.mock import Mock

    speaker = Mock()
    speaker.embed_windows.return_value = np.ones((6, 2))
    service = _SpeakerService()
    eng = _Engine(align=False, result=_trans("不应产生"))
    result = vo.run_vllm_offline(eng, "/x.wav", speaker_engine=speaker, energy_vad=EnergyVAD(),
                                 identify_speakers=True, speaker_service=service,
                                 cancelled=lambda: speaker.embed_windows.called)
    assert not result["segments"] and not eng.transcribe_calls and not service.calls


def test_timed_cut_keeps_speaker_without_inventing_word_times(patched_spk):
    engine = _Engine(result=_trans("Try again later.", [("Try", 0.0, 0.9), ("again", 1.0, 1.8),
                                                        ("later", 2.2, 2.2)]))
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=_SpeakerEngine(),
                                 options={"diarize": True, "with_words": True, "max_segment": 2})
    segments = result["segments"]
    assert [(s["text"], s.get("speaker")) for s in segments] == [("Try ", "A"), ("again later.", "A")]
    assert segments[-1]["words"][-1] == {"text": "later", "start": 2.2, "end": 2.2}


def test_zero_duration_sentence_cannot_vote_for_speaker(patched_spk):
    """真实静音回放中，vLLM 可能给出同起止时间的句子，零重叠不代表分离失败。"""
    engine = _Engine(result=_trans("First. Second.", [("First", 0.0, 0.08), ("Second", 2.88, 2.88)]))
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=_SpeakerEngine(),
                                 options={"diarize": True, "with_words": True})

    assert [s.get("speaker") for s in result["segments"]] == ["A", None]
    assert result["segments"][1]["words"] == [{"text": "Second", "start": 2.88, "end": 2.88}]
    assert "warnings" not in result


def test_run_with_identification(patched_spk):
    """identify_speakers + 声纹库 → speakers 升级为映射，段叠加 speaker_name。"""
    eng = _Engine(align=True, result=_spk_trans())
    svc = _SpeakerService()
    task = {"audio_path": "/x.wav", "identify_speakers": True,
            "options": {"diarize": True, "speaker_id_threshold": 0.4}}
    r = vo.run_vllm_offline(eng, **task, speaker_engine=_SpeakerEngine(),
                            speaker_service=svc, energy_vad=EnergyVAD())

    assert r["speakers"] == [{"label": "A", "speaker_id": "sp1", "name": "张三", "score": 0.9}]
    assert all(s.get("speaker_name") == "张三" for s in r["segments"])
    assert svc.calls and svc.calls[0][1] == 0.4        # id_threshold 透传


def test_run_diarize_disabled_no_speakers(patched_spk):
    """diarize=false → 不分离，无 speaker 字段、无 speakers。"""
    eng = _Engine(align=True, result=_spk_trans())
    task = {"audio_path": "/x.wav", "options": {"diarize": False}}
    r = vo.run_vllm_offline(eng, **task, speaker_engine=_SpeakerEngine(), energy_vad=EnergyVAD())

    assert "speakers" not in r
    assert all("speaker" not in s for s in r["segments"])


def test_run_no_speaker_engine_warns_diarize(patched_spk):
    """未挂说话人引擎但请求 diarize → 软提示，转写不受影响。"""
    eng = _Engine(align=True, result=_spk_trans())
    task = {"audio_path": "/x.wav", "options": {"diarize": True}}
    r = vo.run_vllm_offline(eng, **task)        # speaker_engine=None

    assert "speakers" not in r
    assert "diarize" in r["warnings"]


# ── run_vllm_offline 端到端 ────────────────────────────────
@pytest.fixture
def patched(monkeypatch, tmp_path):
    """写真实 5s wav（_transcribe_progressive 需 sf.read）；默认时长 5s ≤ 切块阈值=单块直转。"""
    import soundfile as sf
    monkeypatch.setattr(vo, "convert_to_wav",
                        lambda i, o: sf.write(o, np.zeros(16000 * 5, dtype="float32"), 16000))
    monkeypatch.setattr(vo, "get_audio_duration", lambda p: 5.0)
    return monkeypatch


def test_run_with_words(patched):
    eng = _Engine(align=True, result=_trans(
        "你好。世界。", [("你", 0.0, 0.2), ("好", 0.25, 0.4), ("世", 1.2, 1.4), ("界", 1.45, 1.6)]))
    prog = []
    task = {"audio_path": "/x.wav", "language": "zh",
            "options": {"with_words": True}}
    r = vo.run_vllm_offline(eng, **task, progress_callback=prog.append)

    assert r["full_text"] == "你好。世界。"
    assert r["align_enabled"] is True and r["punc_enabled"] is True
    assert r["language"] == "zh"
    assert len(r["segments"]) == 2 and r["segments"][0]["words"]    # 按句切：你好。| 世界。
    assert "warnings" not in r
    assert prog[-1] == 1.0
    assert eng.transcribe_calls[0][2] is True          # with_words 透传


def test_run_no_align_fallback(patched):
    eng = _Engine(align=False, result=_trans("整段文本。"))
    task = {"audio_path": "/x.wav", "options": {"with_words": True}}
    r = vo.run_vllm_offline(eng, **task)

    assert r["align_enabled"] is False
    assert len(r["segments"]) == 1 and "words" not in r["segments"][0]
    assert r["segments"][0]["text"] == "整段文本。"
    assert "with_words" in r["warnings"]               # 请求 words 但无对齐器
    assert eng.transcribe_calls[0][2] is False         # align off → 不透传 with_words


def test_run_cancelled_before_transcribe(patched):
    eng = _Engine(align=True, result=_trans("不应产生"))
    task = {"audio_path": "/x.wav", "options": {}}
    r = vo.run_vllm_offline(eng, **task, cancelled=lambda: True)

    assert r["segments"] == [] and r["full_text"] == ""
    assert eng.transcribe_calls == []                  # 取消 → 未触发推理


# ── 长音频逐块转写（进度 / 合并 / 取消粒度）──
def _prog_patch(monkeypatch, tmp_path, duration):
    import soundfile as sf
    monkeypatch.setattr(vo, "convert_to_wav",
                        lambda i, o: sf.write(o, np.zeros(16000 * 6, dtype="float32"), 16000))
    monkeypatch.setattr(vo, "get_audio_duration", lambda p: duration)


def test_run_transcribe_progressive(monkeypatch, tmp_path):
    """长音频(>切块阈值)逐块转写：N 次 transcribe、转写阶段多点递增进度、文本按块合并。"""
    _prog_patch(monkeypatch, tmp_path, duration=600.0)            # >180 → 切块
    eng = _Engine(align=False, chunk_results=[
        _trans("第一段。"), _trans("第二段。"), _trans("第三段。")])
    prog = []
    task = {"audio_path": "/x.wav", "options": {"with_words": False}}
    r = vo.run_vllm_offline(eng, **task, progress_callback=prog.append)

    assert len(eng.transcribe_calls) == 3                        # 逐块
    assert r["full_text"] == "第一段。第二段。第三段。"               # 按块合并（""join）
    mid = [p for p in prog if 0.1 < p < 0.85]
    assert len(mid) >= 2 and mid == sorted(mid)                  # 转写阶段多点递增
    assert prog[-1] == 1.0


def test_run_transcribe_progressive_words_offset(monkeypatch, tmp_path):
    """逐块词级时间戳按块 offset 归到绝对时间（第二块 +~3s）。"""
    _prog_patch(monkeypatch, tmp_path, duration=400.0)           # >180 → 2 块（6s 等分→offset≈3s）
    eng = _Engine(align=True, chunk_results=[
        _trans("你好。", [("你", 0.0, 0.2), ("好", 0.2, 0.4)]),
        _trans("世界。", [("世", 0.0, 0.2), ("界", 0.2, 0.4)])])
    task = {"audio_path": "/x.wav", "options": {"with_words": True}}
    r = vo.run_vllm_offline(eng, **task)

    assert len(eng.transcribe_calls) == 2
    assert r["full_text"] == "你好。世界。"
    all_words = [w for s in r["segments"] for w in s.get("words", [])]
    assert any(w["start"] >= 3.0 for w in all_words)             # 第2块 offset(~3s)+词时间


def test_run_transcribe_progressive_cancel_midway(monkeypatch, tmp_path):
    """逐块转写途中取消：已转写块后即停，结果为空、未跑完所有块。"""
    _prog_patch(monkeypatch, tmp_path, duration=600.0)
    eng = _Engine(align=False, chunk_results=[_trans("一"), _trans("二"), _trans("三")])

    task = {"audio_path": "/x.wav", "options": {"with_words": False}}
    r = vo.run_vllm_offline(eng, **task, cancelled=lambda: bool(eng.transcribe_calls))

    assert r["full_text"] == "" and r["segments"] == []
    assert len(eng.transcribe_calls) == 1                        # 只转写首块即被取消


def test_partial_alignment_keeps_text_and_other_chunks(monkeypatch, tmp_path):
    _prog_patch(monkeypatch, tmp_path, duration=400.0)
    eng = _Engine(chunk_results=[
        _trans("第一。", [("旧词", 0, 0.4)]),
        _trans("第二。", [("第二", 0, 0.4)])])
    r = vo.run_vllm_offline(eng, "/x.wav")
    assert r["warnings"] == ["with_words"]
    assert r["full_text"] == "第一。第二。"
    first, second = r["segments"]
    assert "words" not in first
    assert second["words"] == [{"text": "第二", "start": 3.0, "end": 3.4}]


def test_hints_survive_word_fallback_and_only_echoed_chunk_loses_them(monkeypatch, tmp_path):
    _prog_patch(monkeypatch, tmp_path, 400.0)
    engine = _Engine(chunk_results=[None, None, None])
    calls = []
    def predict(audio, *, language, with_words, chunk_id, context=""):
        calls.append((chunk_id, context, with_words))
        if chunk_id == "0" and with_words:
            raise RuntimeError("alignment unavailable")
        if chunk_id == "1":
            return _trans("芦汀线 白沙线" if context else "第二句。", [("第二句", 0, 0.6)])
        return _trans("有提示。" if context else "无提示。")

    engine.transcribe = predict
    opts = {"context": "调度", "hotwords": ["芦汀线", "白沙线"]}
    result = vo.run_vllm_offline(engine, "/x.wav", options=opts)
    assert result["full_text"] == "有提示。第二句。有提示。"
    assert result["segments"][1]["words"] == [{"text": "第二句", "start": 2.0, "end": 2.6}]
    assert result["warnings"] == ["context", "hotwords", "with_words"]
    hint = "调度\n芦汀线 白沙线"
    assert calls == [("0", hint, True), ("0", hint, False), ("1", hint, True),
                     ("1", "", True), ("2", hint, True)]


def test_cancel_during_second_echo_retry_deduplicates_warnings(monkeypatch, tmp_path):
    from threading import Event

    _prog_patch(monkeypatch, tmp_path, 400.0)
    engine = _Engine(align=False, chunk_results=[None, None])
    cancelled = Event()

    def predict(audio, *, language, with_words, chunk_id, context=""):
        if context:
            return _trans("芦汀线 白沙线")
        if chunk_id == "1":
            cancelled.set()
        return _trans("收到。")

    engine.transcribe = predict
    opts = {"context": "调度", "hotwords": ["芦汀线", "白沙线"]}
    result = vo.run_vllm_offline(engine, "/x.wav", options=opts, cancelled=cancelled.is_set)
    assert result["segments"] == [] and result["full_text"] == ""
    assert result["warnings"] == ["context", "hotwords"]


@pytest.mark.parametrize("failure", ["echo", "empty", "error", "punctuation"])
def test_failed_echo_retry_preserves_other_chunks_without_words(monkeypatch, tmp_path, failure):
    _prog_patch(monkeypatch, tmp_path, 400.0)
    engine = _Engine(align=False, chunk_results=[None, None])
    def predict(audio, *, language, with_words, chunk_id, context=""):
        if chunk_id == "0":
            return _trans("保留。")
        if context or failure == "echo":
            return _trans("芦汀线 白沙线")
        if failure == "error":
            raise RuntimeError("retry failed")
        return _trans("……" if failure == "punctuation" else "")

    engine.transcribe = predict
    result = vo.run_vllm_offline(engine, "/x.wav", options={"hotwords": ["芦汀线", "白沙线"]})
    assert result["warnings"] == ["hotwords", "asr"]
    assert result["full_text"] == "保留。"
    assert [s["text"] for s in result["segments"]] == ["保留。", "[识别失败]"]


@pytest.mark.parametrize(("left", "right", "expected"), [
    ("前句。", "后句。", "前句。后句。"), ("110", "220", "110 220"), ("call", "dispatch", "call dispatch"),
])
def test_failed_echo_between_timed_chunks_only_marks_the_failed_segment(monkeypatch, tmp_path, left, right, expected):
    _prog_patch(monkeypatch, tmp_path, 400.0)
    engine = _Engine(chunk_results=[None, None, None])

    def predict(audio, *, language, with_words, chunk_id, context=""):
        text = [left, "芦汀线 白沙线", right][int(chunk_id)]
        return _trans(text, [(text, 0, 0.6)])

    engine.transcribe = predict
    result = vo.run_vllm_offline(engine, "/x.wav", options={"hotwords": ["芦汀线", "白沙线"]})
    assert result["full_text"] == expected
    assert result["warnings"] == ["hotwords", "asr"]
    first, failed, last = result["segments"]
    assert failed == {"text": "[识别失败]", "start": 2.0, "end": 4.0}
    assert first["words"][0]["start"] == 0.0
    assert last["words"][0]["start"] == 4.0


def test_timestamp_inference_failure_retries_text_only(patched):
    from unittest.mock import Mock

    eng = _Engine()
    eng.transcribe = Mock(side_effect=[ValueError("alignment failed"), _trans("保留文本")])
    r = vo.run_vllm_offline(eng, "/x.wav")
    assert [c.kwargs["with_words"] for c in eng.transcribe.call_args_list] == [True, False]
    assert r["full_text"] == "保留文本"
    assert r["warnings"] == ["with_words"]
    assert "words" not in r["segments"][0]


@pytest.mark.parametrize(("path", "flag"), [("src/ReadMe.MD", "dry=true"), ("srcReadMeMD", "drytrue")])
def test_segments_protect_word_internal_period_but_split_between_words(patched, path, flag):
    text = "Open src/ReadMe.MD --dry=true now.Next task."
    eng = _Engine(result=_trans(text, [("Open", 0, 0.3), (path, 0.3, 1), (flag, 1, 1.6),
                                      ("now", 1.6, 2), ("Next", 2, 2.5), ("task", 2.5, 3)]))
    result = vo.run_vllm_offline(eng, "/x.wav")
    segments = result["segments"]
    assert [s["text"] for s in segments] == ["Open src/ReadMe.MD --dry=true now.", "Next task."]
    assert [[w["text"] for w in s["words"]] for s in segments] == [
        ["Open", "src/ReadMe.MD", "dry=true", "now"], ["Next", "task"]]
    assert "warnings" not in result


def test_segments_preserve_leading_punctuation_with_verified_words(patched):
    eng = _Engine(result=_trans("！你好。", [("你好", 0, 0.4)]))
    r = vo.run_vllm_offline(eng, "/x.wav")
    assert r["segments"][0]["text"] == r["full_text"] == "！你好。"
    assert r["segments"][0]["words"] == [{"text": "你好", "start": 0, "end": 0.4}]


@pytest.mark.parametrize("failed", [True, False])
def test_cancel_during_transcribe_skips_retry_and_alignment(patched, failed):
    from unittest.mock import Mock

    engine = _Engine(align=True)
    engine.transcribe = Mock(side_effect=[RuntimeError("alignment failed"), _trans("文本")]
                             if failed else [_trans("文本")])
    engine.aligner = Mock()
    result = vo.run_vllm_offline(engine, "/input.wav", cancelled=lambda: engine.transcribe.called)
    engine.transcribe.assert_called_once()
    engine.aligner.align.assert_not_called()
    assert result["segments"] == [] and result["full_text"] == ""


@pytest.mark.parametrize("repaired", [False, True])
def test_mixed_english_chunks_preserve_boundaries_and_language(monkeypatch, tmp_path, repaired):
    from unittest.mock import Mock

    _prog_patch(monkeypatch, tmp_path, duration=400.0)
    eng = _Engine(chunk_results=[
        ASRResult(" the", "English", (WordTime("the", 0, 0.2),)),
        ASRResult("train. ", "English", (WordTime("wrong", 0, 0.2),))])
    eng.aligner = Mock()
    eng.aligner.align.return_value = [{"text": "train", "start": 0.1, "end": 0.3}] if repaired else []
    result = vo.run_vllm_offline(eng, "/x.wav", options={"with_punc": True})
    eng.aligner.align.assert_called_once()
    assert result["language"] == "English"
    assert result["full_text"] == "".join(s["text"] for s in result["segments"]) == "the train."
    assert set(result["warnings"]) == ({"with_punc"} if repaired else {"with_punc", "with_words"})
    assert result["segments"][0]["words"][0]["start"] == 0
    if repaired:
        assert result["segments"][-1]["words"][-1]["start"] == 3.1


def test_vllm_speaker_and_words_fail_independently(patched_spk):
    from unittest.mock import Mock

    engine = _Engine(result=_trans("保留正文"))
    engine.aligner = Mock()
    engine.aligner.align.side_effect = RuntimeError("private")
    speaker = Mock()
    speaker.embed_windows.side_effect = RuntimeError("private")
    result = vo.run_vllm_offline(engine, "/x.wav", speaker_engine=speaker, options={"with_punc": True})
    assert result["full_text"] == "保留正文"
    assert sorted(result["warnings"]) == ["diarize", "with_punc", "with_words"]
    assert "private" not in str(result)
    speaker.embed_windows.assert_called_once()
    engine.aligner.align.assert_called_once()


def test_no_speech_does_not_need_disabled_components(patched):
    result = vo.run_vllm_offline(_Engine(align=False), "/x.wav",
                                 options={"with_punc": True, "with_words": True, "diarize": True})
    assert result["segments"] == []
    assert "warnings" not in result


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("noise", [True, False])
def test_non_speech_never_starts_models(patched, enabled, noise):
    from unittest.mock import Mock
    import soundfile as sf

    if noise:
        samples = np.random.default_rng(103).uniform(-0.05, 0.05, 80000)
        patched.setattr(vo, "convert_to_wav", lambda i, o: sf.write(o, samples, 16000))
    engine = _Engine(align=enabled, result=_trans("幻觉。"))
    detector = Mock(return_value=False)
    engine.new_speech_detector = lambda: detector
    speaker, service = Mock(), Mock()
    progress = []
    result = vo.run_vllm_offline(
        engine, "/x.wav", language="English", speaker_engine=speaker if enabled else None,
        speaker_service=service, identify_speakers=enabled, progress_callback=progress.append,
        options={"diarize": enabled, "with_words": True, "with_punc": True})
    assert result == {"full_text": "", "segments": [], "language": "English",
                      "align_enabled": enabled, "punc_enabled": True}
    assert progress == sorted(progress) and progress[-1] == 1
    assert not engine.transcribe_calls
    speaker.embed_windows.assert_not_called()
    service.map_and_enroll_clusters.assert_not_called()


def test_non_speech_chunk_keeps_progress_and_next_word_offset(monkeypatch, tmp_path):
    import soundfile as sf

    _prog_patch(monkeypatch, tmp_path, duration=400)
    samples = np.r_[np.zeros(48000), np.full(48000, 0.001)]
    monkeypatch.setattr(vo, "convert_to_wav", lambda i, o: sf.write(o, samples, 16000))
    engine = _Engine(chunk_results=[_trans("好。", [("好", 0.1, 0.3)]), _trans("多余")])
    engine.new_speech_detector = lambda: np.any
    progress = []
    result = vo.run_vllm_offline(engine, "/x.wav", progress_callback=progress.append)
    assert len(engine.transcribe_calls) == 1 and result["full_text"] == "好。"
    assert result["segments"][0]["words"][0]["start"] == 3.1
    assert progress == [0.05, 0.1, 0.475, 0.85, 1.0]


def test_cancelling_speech_check_skips_remaining_audio(patched):
    from unittest.mock import Mock

    engine = _Engine(result=_trans("多余"))
    detector = Mock(return_value=False)
    engine.new_speech_detector = lambda: detector
    result = vo.run_vllm_offline(engine, "/x.wav", cancelled=lambda: detector.called)
    detector.assert_called_once()
    assert result["segments"] == [] and not engine.transcribe_calls
