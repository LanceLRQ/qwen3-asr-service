"""VLLMASREngine 封装单元测试（mock Qwen3ASRModel，不依赖 vLLM / GPU）。

绕过 load()（不 import qwen_asr），直接注入 mock _model 验证三段式调用序、
chunk_size_sec 钳制与会话级覆盖。standard venv 即可运行。
"""
from types import SimpleNamespace

import numpy as np

from app.engines.vllm_asr_engine import (
    VLLMASREngine, clamp_chunk_size_sec, CHUNK_SIZE_SEC_MIN, CHUNK_SIZE_SEC_MAX,
)


def test_clamp_chunk_size_sec():
    assert clamp_chunk_size_sec(0.1) == CHUNK_SIZE_SEC_MIN
    assert clamp_chunk_size_sec(99) == CHUNK_SIZE_SEC_MAX
    assert clamp_chunk_size_sec(1.5) == 1.5


class _MockModel:
    def __init__(self):
        self.calls = []

    def init_streaming_state(self, language=None, chunk_size_sec=None,
                             unfixed_chunk_num=None, unfixed_token_num=None):
        self.calls.append(("init", language, chunk_size_sec, unfixed_chunk_num, unfixed_token_num))
        return SimpleNamespace(text="", language=language or "")

    def streaming_transcribe(self, pcm, state):
        self.calls.append(("feed", int(pcm.size)))
        state.text += "x"
        state.language = "Chinese"
        return state

    def finish_streaming_transcribe(self, state):
        self.calls.append(("finish",))
        state.text += "。"
        return state


def _engine_with_model(**kw):
    eng = VLLMASREngine(**kw)
    eng._model = _MockModel()
    return eng


def test_engine_clamps_init_chunk_size():
    eng = VLLMASREngine(chunk_size_sec=99)
    assert eng.chunk_size_sec == CHUNK_SIZE_SEC_MAX


def test_new_state_uses_engine_chunk_size():
    eng = _engine_with_model(chunk_size_sec=2.0)
    eng.new_state(language="Chinese")
    assert eng._model.calls[0] == ("init", "Chinese", 2.0, 2, 5)


def test_new_state_chunk_size_override_clamped():
    eng = _engine_with_model(chunk_size_sec=1.0)
    eng.new_state(chunk_size_sec=99)              # 越界 → 钳到上限
    assert eng._model.calls[0][2] == CHUNK_SIZE_SEC_MAX


def test_feed_and_finish_sequence():
    eng = _engine_with_model()
    st = eng.new_state()
    t1, _ = eng.feed(np.zeros(1600, np.float32), st)
    t2, _ = eng.feed(np.zeros(1600, np.float32), st)
    tf, lang = eng.finish(st)
    assert (t1, t2, tf) == ("x", "xx", "xx。")
    assert lang == "Chinese"
    assert [c[0] for c in eng._model.calls] == ["init", "feed", "feed", "finish"]


def test_is_loaded(monkeypatch):
    from unittest.mock import Mock

    empty_cache = Mock()
    monkeypatch.setattr("torch.cuda.empty_cache", empty_cache)
    eng = VLLMASREngine()
    assert eng.is_loaded is False
    eng._model = _MockModel()
    assert eng.is_loaded is True
    eng.unload()
    assert eng.is_loaded is False
    empty_cache.assert_called_once()


def test_align_device_normalized():
    """对齐器设备规范化为小写；缺省/None → cuda（OOM 时可经 --vllm-align-device cpu 移出 GPU）。"""
    assert VLLMASREngine()._align_device == "cuda"
    assert VLLMASREngine(align_device="CPU")._align_device == "cpu"
    assert VLLMASREngine(align_device=None)._align_device == "cuda"


def test_infer_batch_size_default_bounded():
    """对齐/ASR 批大小默认有界（4，非 -1）：防长音频把全部 180s 块一次对齐致 OOM。"""
    assert VLLMASREngine()._infer_batch_size == 4
    assert VLLMASREngine(infer_batch_size=1)._infer_batch_size == 1


def test_speech_detectors_isolate_partial_frames_and_reject_spikes():
    from unittest.mock import Mock

    engine = _engine_with_model()
    engine._speech_model = Mock(side_effect=lambda frame, sr: frame[0])
    first, second = engine.new_speech_detector(), engine.new_speech_detector()
    speech = np.ones(512, np.float32)
    assert not first(speech[:320])
    assert not second(speech)
    assert not first(speech[320:])
    assert not second(speech * 0)
    assert first(speech)
    assert not second(speech)
    assert second(speech)
    engine._speech_model.assert_not_called()


def test_speech_spans_preserve_tail_and_isolate_model_state(monkeypatch):
    import sys

    engine = _engine_with_model()
    engine._speech_model = SimpleNamespace(used=False)
    wav = np.ones(32004, np.float32)

    def timestamps(audio, model, *, sampling_rate, min_speech_duration_ms, min_silence_duration_ms, **kwargs):
        assert (sampling_rate, min_speech_duration_ms, min_silence_duration_ms) == (16000, 180, 350)
        assert not model.used
        model.used = True
        return [{"start": 1600, "end": 9600}, {"start": 19200, "end": len(audio)}]

    monkeypatch.setitem(sys.modules, "silero_vad", SimpleNamespace(get_speech_timestamps=timestamps))
    assert engine.speech_spans(wav, min_speech_ms=180, end_silence_ms=350) == [(100, 600), (1200, 2000)]
    assert not engine._speech_model.used


def test_speech_spans_cancel_during_scan(monkeypatch):
    import sys

    cancelled = False

    def timestamps(audio, model, *, progress_tracking_callback, **kwargs):
        nonlocal cancelled
        cancelled = True
        progress_tracking_callback(10)
        raise AssertionError("取消后不应继续扫描")

    monkeypatch.setitem(sys.modules, "silero_vad", SimpleNamespace(get_speech_timestamps=timestamps))
    engine = _engine_with_model()
    assert engine.speech_spans(np.ones(16000, np.float32), min_speech_ms=200,
                               end_silence_ms=300, cancelled=lambda: cancelled) == []
