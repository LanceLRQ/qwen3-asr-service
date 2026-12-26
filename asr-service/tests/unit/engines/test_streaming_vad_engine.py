"""app/engines/streaming_vad_engine.py 测试（mock self._model.generate）。

在线 VAD value 语义已对照已装 funasr==1.3.1 核实
（fsmn_vad_streaming/model.py:576 注释：[beg,-1]/[-1,end]/[beg,end]/[]）。
"""
from unittest.mock import MagicMock

import numpy as np
import pytest

from app.engines.vad_engine import VADEngine
from app import config as cfg


def _sve(gen_return):
    vad = VADEngine()
    vad._model = MagicMock()
    vad._model.generate.return_value = gen_return
    return vad.create_session(), vad


def test_requires_loaded_model():
    vad = VADEngine()  # _model 为 None
    with pytest.raises(RuntimeError):
        vad.create_session()


def test_online_offline_share_inference_lock():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    session, vad = _sve([])
    started, finish, offline = Event(), Event(), Event()

    def generate(**kwargs):
        if "cache" in kwargs:
            started.set()
            assert finish.wait(4)
        else:
            offline.set()
        return []

    vad._model.generate.side_effect = generate
    with ThreadPoolExecutor(2) as executor:
        stream = executor.submit(session.feed, np.zeros(3200))
        assert started.wait(2)
        file = executor.submit(vad.detect, "offline.wav")
        try:
            assert not offline.wait(0.1)
        finally:
            finish.set()
        assert stream.result() == file.result() == []
        assert offline.is_set()


def test_parse_start():
    sve, _ = _sve([{"value": [[100, -1]]}])
    assert sve.feed(np.zeros(10, dtype=np.float32)) == \
        [{"type": "start", "start": 100, "end": None}]


def test_parse_end():
    sve, _ = _sve([{"value": [[-1, 800]]}])
    assert sve.feed(np.zeros(10, dtype=np.float32)) == \
        [{"type": "end", "start": None, "end": 800}]


def test_parse_complete():
    sve, _ = _sve([{"value": [[100, 800]]}])
    assert sve.feed(np.zeros(10, dtype=np.float32)) == \
        [{"type": "complete", "start": 100, "end": 800}]


def test_parse_empty_value():
    sve, _ = _sve([{"value": []}])
    assert sve.feed(np.zeros(10, dtype=np.float32)) == []


def test_parse_no_result():
    sve, _ = _sve([])
    assert sve.feed(np.zeros(10, dtype=np.float32)) == []


def test_parse_multiple_events_in_order():
    sve, _ = _sve([{"value": [[100, -1], [-1, 800]]}])
    evs = sve.feed(np.zeros(10, dtype=np.float32))
    assert [e["type"] for e in evs] == ["start", "end"]


def test_interleaved_sessions_flush_and_restore_offline_threshold():
    _, vad = _sve([])
    a = vad.create_session(chunk_ms=200, max_end_silence_ms=300)
    b = vad.create_session(chunk_ms=100, max_end_silence_ms=1200)
    thresholds = []

    def generate(*, input, max_end_silence_time, **kwargs):
        if "cache" not in kwargs:
            assert max_end_silence_time == cfg.VAD_MAX_SILENCE
            return [{"value": [[0, 400]]}]
        cache = kwargs["cache"]
        threshold = cache.setdefault("threshold", max_end_silence_time)
        assert threshold == max_end_silence_time
        assert kwargs["chunk_size"] == (200 if threshold == 300 else 100)
        assert kwargs["fs"] == 16000
        cache["ms"] = cache.get("ms", 0) + len(input) // 16
        if kwargs["is_final"]:
            thresholds.append(threshold)
            return [{"value": [[0, cache["ms"]]]}]
        return []

    vad._model.generate.side_effect = generate
    for _ in range(2):
        assert a.feed(np.zeros(3200)) == b.feed(np.zeros(1600)) == []
    assert a.flush() == [{"type": "complete", "start": 0, "end": 400}]
    assert a.flush() == []
    assert vad.detect("offline.wav") == [(0, 400)]
    assert b.flush() == [{"type": "complete", "start": 0, "end": 200}]
    # OpenAI commit 后可续传，时间仍从本次会话起点计。
    a.feed(np.zeros(3200))
    assert a.flush() == [{"type": "complete", "start": 400, "end": 600}]
    assert thresholds == [300, 1200, 300]
    a.close()
    b.close()
    with pytest.raises(RuntimeError):
        a.feed(np.zeros(3200))
