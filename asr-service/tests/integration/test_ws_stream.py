"""实时端点集成测试：真实 VadOfflineBackend 多会话准入、断连清理、错误信封、未注入后端。

模型层全程 mock（vad._model / asr）；不加载真实权重、不触网。
"""
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient

from app.engines.asr_result import BackendCapabilities
from app.api import ws_routes


def _client(backend):
    ws_routes.init_ws_stream(backend)
    app = FastAPI()
    app.include_router(ws_routes.ws_router_stream)
    return TestClient(app)


# ─── 真实 backend 并发准入 ───

def test_real_backend_concurrent_limit_1013():
    from app.engines.vad_engine import VADEngine
    from app.runtime.stream_session import VadOfflineBackend

    vad = VADEngine()
    vad._model = MagicMock()
    asr = MagicMock()
    asr.capabilities = BackendCapabilities(word_timestamps=False)
    backend = VadOfflineBackend(asr, vad, None, max_sessions=1, asr_concurrency=1)
    client = _client(backend)
    try:
        with client.websocket_connect("/v2/asr/stream") as ws1:
            assert ws1.receive_json()["type"] == "session.created"
            # 已达上限，第二个连接被 1013 拒
            with pytest.raises(WebSocketDisconnect) as exc:
                with client.websocket_connect("/v2/asr/stream") as ws2:
                    ws2.receive_json()
            assert exc.value.code == 1013
    finally:
        backend.shutdown()


def test_real_backend_releases_after_disconnect():
    """断连后会话计数释放，后续仍可接入。"""
    from app.engines.vad_engine import VADEngine
    from app.runtime.stream_session import VadOfflineBackend

    vad = VADEngine()
    vad._model = MagicMock()
    asr = MagicMock()
    asr.capabilities = BackendCapabilities(word_timestamps=False)
    backend = VadOfflineBackend(asr, vad, None, max_sessions=1, asr_concurrency=1)
    client = _client(backend)
    try:
        with client.websocket_connect("/v2/asr/stream") as ws:
            ws.receive_json()           # 占用唯一名额，断开后应释放
        # 再次连接应成功（名额已释放）
        with client.websocket_connect("/v2/asr/stream") as ws2:
            assert ws2.receive_json()["type"] == "session.created"
    finally:
        backend.shutdown()


# ─── 错误信封 / 未注入后端 ───

class _ErrorSession:
    def configure(self, msg):
        pass

    async def feed_audio(self, data):
        raise RuntimeError("boom")
        yield  # noqa: 使其成为 async generator

    async def flush(self):
        return
        yield


class _ErrorBackend:
    mode = "standard"
    backend = "vad-offline"
    capabilities = {"partial_results": False, "word_timestamps": False, "languages_auto": True}

    def __init__(self):
        self.released = False

    async def acquire(self):
        return True

    def create_session(self, sid):
        return _ErrorSession()

    def release(self, session):
        self.released = True


def test_feed_error_emits_error_envelope_without_disconnect():
    backend = _ErrorBackend()
    client = _client(backend)
    with client.websocket_connect("/v2/asr/stream") as ws:
        ws.receive_json()                       # session.created
        ws.send_json({"type": "start"})
        ws.send_bytes(b"\x00\x00\x00\x00")
        err = ws.receive_json()
        assert err["type"] == "error"
        assert err["code"] == "feed_failed"
        # 非致命，连接仍在 → stop 正常收尾
        ws.send_json({"type": "stop"})
        closed = ws.receive_json()
        assert closed["type"] == "session.closed"
    assert backend.released is True


def test_backend_not_initialized_closes_1011():
    ws_routes.init_ws_stream(None)
    app = FastAPI()
    app.include_router(ws_routes.ws_router_stream)
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/v2/asr/stream") as ws:
            ws.receive_json()
    assert exc.value.code == 1011


def test_public_vad_punc_and_speaker_without_private_model_fields():
    import numpy as np
    from types import SimpleNamespace
    from app.engines.asr_result import ASRResult
    from app.runtime.stream_session import VadOfflineBackend

    vad = MagicMock(spec=["create_session", "source"], source="test")
    stream = MagicMock(spec=["feed", "flush", "close"])
    vad.create_session.return_value = stream
    stream.feed.return_value = [{"type": "start", "start": 0, "end": None}]
    stream.flush.return_value = []
    punc = SimpleNamespace(restore=MagicMock(return_value="Hello."))
    speaker = SimpleNamespace(embed_segment=MagicMock(return_value=np.ones(192) / np.sqrt(192)))
    asr = SimpleNamespace(capabilities=BackendCapabilities(),
                          transcribe_array=MagicMock(return_value=ASRResult("Hello")))
    backend = VadOfflineBackend(asr, vad, punc, speaker=speaker)
    try:
        with _client(backend).websocket_connect("/v2/asr/stream") as ws:
            assert ws.receive_json()["type"] == "session.created"
            ws.send_json({"type": "start", "max_end_silence_ms": 500,
                          "with_punc": True, "diarize": True})
            ws.send_bytes((np.ones(32000, dtype="<i2") * 300).tobytes())
            ws.send_json({"type": "stop"})
            final = ws.receive_json()
            assert final["type"] == "final" and final["text"] == "Hello."
            assert (final["start"], final["end"], final["speaker"]) == (0, 2000, "A")
            assert ws.receive_json()["type"] == "session.closed"
        vad.create_session.assert_called_once_with(chunk_ms=200, max_end_silence_ms=500)
        stream.flush.assert_called_once()
        stream.close.assert_called_once()
        speaker.embed_segment.assert_called_once()
        punc.restore.assert_called_once_with("Hello")
        asr.transcribe_array.assert_called_once()
    finally:
        backend.shutdown()


@pytest.mark.parametrize("tail", [False, True])
@pytest.mark.parametrize("case", ["failure", "success", "disabled", "asr"])
def test_ws_degradation_never_replays_or_leaks(case, tail):
    from types import SimpleNamespace
    from app.engines.asr_result import ASRResult
    from app.runtime.stream_session import VadOfflineBackend

    event = {"type": "complete", "start": 1000, "end": 3000}
    vad = MagicMock(source="fake")
    vad.create_session.return_value.feed.return_value = [] if tail else [event]
    vad.create_session.return_value.flush.return_value = [event] if tail else []
    error = RuntimeError("private-token")
    asr = SimpleNamespace(capabilities=BackendCapabilities(word_timestamps=True, punctuation=True),
                          transcribe_array=MagicMock(return_value=ASRResult("Good", "English")))
    punc = SimpleNamespace(restore=MagicMock(return_value="Good."))
    speaker = SimpleNamespace(embed_segment=MagicMock(return_value=[1., 0.]))
    aligner = SimpleNamespace(align=MagicMock(return_value=[{"text": "Good", "start": 0.1, "end": 0.8}]))
    if case == "failure":
        punc.restore.side_effect = speaker.embed_segment.side_effect = aligner.align.side_effect = error
    if case == "asr":
        asr.transcribe_array.side_effect = error
    backend = VadOfflineBackend(asr, vad, punc, speaker=speaker, aligner=aligner)
    try:
        with _client(backend).websocket_connect("/v2/asr/stream") as ws:
            assert ws.receive_json()["type"] == "session.created"
            enabled = case != "disabled"
            ws.send_json(dict(type="start", with_words=enabled, with_punc=enabled, diarize=enabled))
            ws.send_bytes(b"\x01\x00" * 48000)
            ws.send_json({"type": "stop"})
            frames = []
            while (frame := ws.receive_json())["type"] != "session.closed":
                frames.append(frame)
        assert "private-token" not in str(frames)
        asr.transcribe_array.assert_called_once()
        assert asr.transcribe_array.call_args.kwargs["with_words"] is False
        if case == "asr":
            assert len(frames) == 1 and frames[0]["type"] == "error" and frames[0]["fatal"]
            aligner.align.assert_not_called()
            return
        final, = [m for m in frames if m["type"] == "final"]
        assert "warnings" not in final and final["seg_id"] == 0
        assert final["text"] == ("Good." if case == "success" else "Good")
        assert punc.restore.call_count == speaker.embed_segment.call_count == aligner.align.call_count == int(enabled)
        if case == "success":
            assert len(frames) == 1 and final["speaker"] == "A"
            assert final["words"] == [{"text": "Good", "start": 1.1, "end": 1.8}]
            assert aligner.align.call_args.args[1:] == ("Good.", "English")
        else:
            assert "words" not in final and "speaker" not in final
            warning, = [m for m in frames if m["type"] == "error"]
            assert not warning["fatal"]
            if case == "failure":
                assert warning["code"] == "auxiliary_failed" and warning["seg_id"] == 0
                assert all(warning["message"].count(k) == 1 for k in ("diarize", "with_words", "with_punc"))
            else:
                assert warning["code"] == "params_ignored" and "with_punc" in warning["message"]
    finally:
        backend.shutdown()
