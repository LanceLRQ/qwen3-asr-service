"""实时兼容 WS 集成测试（TestClient.websocket_connect + FakeBackend）。

不加载模型；FakeSession 在 flush 时产可控 final。覆盖：OpenAI session.created→update→
append(base64)→commit→completed；DashScope run-task→帧→finish-task→result-generated→
task-finished + 连接复用；鉴权 1008、容量 1013、invalid_config。
"""
import base64

import pytest

import app.config as cfg
from app.api.compat import ws_bridge
from app.api.compat.dashscope_ws_routes import build_dashscope_ws_router
from app.api.compat.openai_ws_routes import build_openai_ws_router

OPENAI_WS = "/compat/openai/v1/realtime"
DASHSCOPE_WS = "/compat/dashscope/api-ws/v1/inference"

FINAL = {"type": "final", "seg_id": 0, "text": "你好世界", "start": 0, "end": 1000,
         "words": [{"text": "你好", "start": 0.0, "end": 0.5},
                   {"text": "世界", "start": 0.5, "end": 1.0}]}


class FakeSession:
    def __init__(self, flush_finals=None):
        self.configured = []
        self._flush_finals = flush_finals if flush_finals is not None else [FINAL]

    def configure(self, msg):
        self.configured.append(msg)
        fs = msg.get("audio_fs")
        if fs is not None and fs < 0:
            raise ValueError(f"audio_fs 非法: {fs}")
        return []

    async def feed_audio(self, pcm):
        return
        yield   # 使其成为 async generator（feed 不产 final）

    async def flush(self):
        for f in self._flush_finals:
            yield f


class FakePartialSession(FakeSession):
    """模拟 vLLM 路线 A：feed_audio 产 2 个累计 partial，flush 产整句 final（R2 用）。"""

    async def feed_audio(self, pcm):
        yield {"type": "partial", "seg_id": 0, "text": "你好"}
        yield {"type": "partial", "seg_id": 0, "text": "你好世界"}


class FakeBackend:
    mode = "standard"
    backend = "vad-offline"
    capabilities = {"partial_results": False, "word_timestamps": True}

    def __init__(self, session_factory=None, capacity=10):
        self._factory = session_factory or (lambda: FakeSession())
        self._capacity = capacity
        self._active = 0
        self.released = 0

    async def acquire(self):
        if self._active >= self._capacity:
            return False
        self._active += 1
        return True

    def create_session(self, sid):
        return self._factory()

    def release(self, session):
        self._active = max(0, self._active - 1)
        self.released += 1


@pytest.fixture
def ws_app(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    def _make(backend, api_key=""):
        monkeypatch.setattr(cfg, "API_KEY", api_key)
        ws_bridge.init_compat_ws(backend)
        app = FastAPI()
        app.include_router(build_openai_ws_router())
        app.include_router(build_dashscope_ws_router())
        return TestClient(app)

    return _make


# ─── OpenAI Realtime ───

def test_openai_full_flow(ws_app):
    backend = FakeBackend()
    client = ws_app(backend)
    with client.websocket_connect(OPENAI_WS) as ws:
        created = ws.receive_json()
        assert created["type"] == "session.created"
        assert created["session"]["object"] == "realtime.transcription_session"

        ws.send_json({"type": "session.update", "session": {"audio": {"input": {
            "format": {"rate": 16000}, "transcription": {"language": "zh"}}}}})
        updated = ws.receive_json()
        assert updated["type"] == "session.updated"
        # 回显服务端采用的采样率（客户端据此可检测 mismatch）
        assert updated["session"]["audio"]["input"]["format"]["rate"] == 16000

        ws.send_json({"type": "input_audio_buffer.append",
                      "audio": base64.b64encode(b"\x00\x00" * 100).decode()})
        ws.send_json({"type": "input_audio_buffer.commit"})

        # 手动 commit：立即回 committed + item.created，随后 completed（同一 item_id）
        committed = ws.receive_json()
        created = ws.receive_json()
        ev = ws.receive_json()
        assert committed["type"] == "input_audio_buffer.committed"
        assert created["type"] == "conversation.item.created"
        assert ev["type"] == "conversation.item.input_audio_transcription.completed"
        assert ev["transcript"] == "你好世界"
        assert committed["item_id"] == created["item"]["id"] == ev["item_id"] == "item_0"
        assert "delta" not in ev["type"]   # Stage A 不发逐字增量
    assert backend.released == 1


def test_openai_session_update_no_rate_echoes_default(ws_app):
    client = ws_app(FakeBackend())
    with client.websocket_connect(OPENAI_WS) as ws:
        ws.receive_json()   # session.created
        ws.send_json({"type": "session.update", "session": {}})   # 未声明 rate
        updated = ws.receive_json()
        # OpenAI pcm16 惯例默认 24000，回显让客户端可见服务端假设
        assert updated["session"]["audio"]["input"]["format"]["rate"] == 24000


def test_openai_invalid_config(ws_app):
    client = ws_app(FakeBackend())
    with client.websocket_connect(OPENAI_WS) as ws:
        ws.receive_json()   # session.created
        # rate=-1 → cfg audio_fs=-1 → configure 抛 ValueError → error
        ws.send_json({"type": "session.update", "session": {"audio": {"input": {
            "format": {"rate": -1}}}}})
        ev = ws.receive_json()
        assert ev["type"] == "error"
        assert ev["error"]["code"] == "invalid_config"


def test_openai_multiple_finals_increment_item_id(ws_app):
    backend = FakeBackend(session_factory=lambda: FakeSession(
        flush_finals=[dict(FINAL, text="第一句"), dict(FINAL, text="第二句")]))
    client = ws_app(backend)
    with client.websocket_connect(OPENAI_WS) as ws:
        ws.receive_json()
        ws.send_json({"type": "session.update", "session": {}})
        ws.receive_json()
        ws.send_json({"type": "input_audio_buffer.append",
                      "audio": base64.b64encode(b"\x00\x00" * 100).decode()})
        ws.send_json({"type": "input_audio_buffer.commit"})
        # 有音频时 commit 回执 item_0；随后两句 final 各自 completed，第二句自行提交。
        assert ws.receive_json()["type"] == "input_audio_buffer.committed"
        assert ws.receive_json()["type"] == "conversation.item.created"
        e0 = ws.receive_json()
        assert e0["type"] == "conversation.item.input_audio_transcription.completed"
        assert e0["item_id"] == "item_0" and e0["transcript"] == "第一句"
        assert ws.receive_json()["type"] == "input_audio_buffer.committed"
        assert ws.receive_json()["type"] == "conversation.item.created"
        e1 = ws.receive_json()
        assert e1["item_id"] == "item_1" and e1["transcript"] == "第二句"


# ─── DashScope Realtime ───

def test_dashscope_full_flow(ws_app):
    backend = FakeBackend()
    client = ws_app(backend)
    with client.websocket_connect(DASHSCOPE_WS) as ws:
        ws.send_json({"header": {"action": "run-task", "task_id": "task-1", "streaming": "duplex"},
                      "payload": {"task_group": "audio",
                                  "parameters": {"sample_rate": 16000, "language_hints": ["zh"]}}})
        started = ws.receive_json()
        assert started["header"]["event"] == "task-started"
        assert started["header"]["task_id"] == "task-1"

        ws.send_bytes(b"\x00\x00" * 100)
        ws.send_json({"header": {"action": "finish-task", "task_id": "task-1"}})

        result = ws.receive_json()
        assert result["header"]["event"] == "result-generated"
        assert result["header"]["task_id"] == "task-1"
        sent = result["payload"]["output"]["sentence"]
        assert sent["sentence_end"] is True
        assert sent["text"] == "你好世界"
        assert sent["begin_time"] == 0 and sent["end_time"] == 1000
        # words 秒→毫秒
        assert sent["words"][0] == {"begin_time": 0, "end_time": 500,
                                    "text": "你好", "punctuation": ""}

        finished = ws.receive_json()
        assert finished["header"]["event"] == "task-finished"


def test_dashscope_connection_reuse(ws_app):
    backend = FakeBackend()
    client = ws_app(backend)
    with client.websocket_connect(DASHSCOPE_WS) as ws:
        # 第一轮
        ws.send_json({"header": {"action": "run-task", "task_id": "t1"}, "payload": {}})
        assert ws.receive_json()["header"]["task_id"] == "t1"
        ws.send_json({"header": {"action": "finish-task"}})
        assert ws.receive_json()["header"]["event"] == "result-generated"
        assert ws.receive_json()["header"]["event"] == "task-finished"
        # 第二轮（同连接复用）
        ws.send_json({"header": {"action": "run-task", "task_id": "t2"}, "payload": {}})
        started2 = ws.receive_json()
        assert started2["header"]["event"] == "task-started"
        assert started2["header"]["task_id"] == "t2"
        ws.send_json({"header": {"action": "finish-task"}})
        assert ws.receive_json()["header"]["event"] == "result-generated"
        assert ws.receive_json()["header"]["event"] == "task-finished"
    assert backend.released == 1   # 整连接只释放一次（跨两轮）


@pytest.mark.parametrize("mode", ["standard", "vllm"])
def test_dashscope_new_task_resets_language(ws_app, mode):
    from unittest.mock import MagicMock
    from app.engines.asr_result import BackendCapabilities
    from app.runtime.stream_session import StreamSession
    from app.runtime.vllm_stream_session import EnergyEndpointer, VllmStreamSession

    if mode == "vllm":
        session = VllmStreamSession("sid", None, EnergyEndpointer(), None, None)
    else:
        vad = MagicMock()
        vad.create_session.return_value.flush.return_value = []
        asr = MagicMock(capabilities=BackendCapabilities())
        session = StreamSession("sid", vad, asr, None, None, None)
    client = ws_app(FakeBackend(lambda: session))
    with client.websocket_connect(DASHSCOPE_WS) as ws:
        for i, (params, expected) in enumerate([
            ({"language_hints": ["zh"]}, "Chinese"), ({}, None),
            ({"language_hints": ["en"]}, "English"), ({"language_hints": []}, None),
        ]):
            ws.send_json({"header": {"action": "run-task", "task_id": str(i)},
                          "payload": {"parameters": params}})
            assert ws.receive_json()["header"]["event"] == "task-started"
            assert session.language == expected
            ws.send_json({"header": {"action": "finish-task", "task_id": str(i)}})
            assert ws.receive_json()["header"]["event"] == "task-finished"


def test_dashscope_sentence_ids_preserve_multiple_sentences_and_reset(ws_app):
    texts = ["第一句话。", "接着说第二句。", "最后一句。"]
    backend = FakeBackend(session_factory=lambda: FakeSession(
        flush_finals=[dict(FINAL, text=text) for text in texts]))
    client = ws_app(backend)
    with client.websocket_connect(DASHSCOPE_WS) as ws:
        for task_id in ("first-recording", "second-recording"):
            ws.send_json({"header": {"action": "run-task", "task_id": task_id}, "payload": {}})
            assert ws.receive_json()["header"]["event"] == "task-started"
            ws.send_json({"header": {"action": "finish-task", "task_id": task_id}})
            segments = {}
            ids = []
            for _ in texts:
                result = ws.receive_json()
                assert result["header"]["task_id"] == task_id
                sentence = result["payload"]["output"]["sentence"]
                assert sentence["sentence_end"] is True
                # 模拟按 sentence_id 归并整句的客户端（缺省视为 0）
                # OSGKeyboard keys completed sentences by sentence_id (missing => 0).
                sentence_id = sentence.get("sentence_id", 0)
                ids.append(sentence_id)
                segments[sentence_id] = sentence["text"]
            assert "".join(segments[k] for k in sorted(segments)) == "".join(texts)
            assert ids == [1, 2, 3]
            assert ws.receive_json()["header"]["event"] == "task-finished"


def test_dashscope_partial_and_final_share_sentence_id():
    from app.api.compat.dashscope_ws_routes import DashScopeRealtimeAdapter

    adapter = DashScopeRealtimeAdapter()
    for sentence_id in (1, 2):
        for text in ("你", "你好"):
            event = adapter.translate_partials({"text": text})[0]
            assert event["payload"]["output"]["sentence"]["sentence_id"] == sentence_id
        event = adapter.translate_finals(FINAL)[0]
        assert event["payload"]["output"]["sentence"]["sentence_id"] == sentence_id
    # 新连接独立编号，从 1 开始
    # A separate connection starts its own sequence.
    event = DashScopeRealtimeAdapter().translate_finals(FINAL)[0]
    assert event["payload"]["output"]["sentence"]["sentence_id"] == 1


# ─── 鉴权 / 容量 ───

def test_ws_auth_rejected(ws_app):
    from starlette.websockets import WebSocketDisconnect
    client = ws_app(FakeBackend(), api_key="sk-secret")
    with pytest.raises(WebSocketDisconnect) as ei:
        with client.websocket_connect(OPENAI_WS) as ws:
            ws.receive_json()
    assert ei.value.code == 1008


def test_ws_auth_accepted_with_token(ws_app):
    client = ws_app(FakeBackend(), api_key="sk-secret")
    with client.websocket_connect(OPENAI_WS + "?token=sk-secret") as ws:
        assert ws.receive_json()["type"] == "session.created"


def test_ws_capacity_rejected(ws_app):
    from starlette.websockets import WebSocketDisconnect
    backend = FakeBackend(capacity=0)
    client = ws_app(backend)
    with pytest.raises(WebSocketDisconnect) as ei:
        with client.websocket_connect(DASHSCOPE_WS) as ws:
            ws.receive_json()
    assert ei.value.code == 1013


# ─── R2：实时增量转译（vLLM 路线 A partial）───

def test_openai_r2_partial_delta(ws_app):
    """vLLM 累计 partial → OpenAI delta（增量后缀，与 completed 共用 item_id）。"""
    backend = FakeBackend(session_factory=FakePartialSession)
    client = ws_app(backend)
    with client.websocket_connect(OPENAI_WS) as ws:
        ws.receive_json()                                       # session.created
        ws.send_json({"type": "session.update", "session": {}})
        ws.receive_json()                                       # session.updated
        ws.send_json({"type": "input_audio_buffer.append",
                      "audio": base64.b64encode(b"\x00\x00" * 100).decode()})
        d0 = ws.receive_json()
        d1 = ws.receive_json()
        assert d0["type"] == "conversation.item.input_audio_transcription.delta"
        assert d0["delta"] == "你好" and d0["item_id"] == "item_0"
        assert d1["delta"] == "世界" and d1["item_id"] == "item_0"   # 增量后缀，非累计
        ws.send_json({"type": "input_audio_buffer.commit"})
        assert ws.receive_json()["type"] == "input_audio_buffer.committed"
        assert ws.receive_json()["type"] == "conversation.item.created"
        ev = ws.receive_json()
        assert ev["type"] == "conversation.item.input_audio_transcription.completed"
        assert ev["transcript"] == "你好世界" and ev["item_id"] == "item_0"  # delta 与 completed 同 item


def test_dashscope_r2_intermediate(ws_app):
    """vLLM 累计 partial → DashScope 中间 result-generated(sentence_end=false)，干净直发。"""
    backend = FakeBackend(session_factory=FakePartialSession)
    client = ws_app(backend)
    with client.websocket_connect(DASHSCOPE_WS) as ws:
        ws.send_json({"header": {"action": "run-task", "task_id": "t1"}, "payload": {}})
        assert ws.receive_json()["header"]["event"] == "task-started"
        ws.send_bytes(b"\x00\x00" * 100)
        for txt in ("你好", "你好世界"):
            r = ws.receive_json()
            assert r["header"]["event"] == "result-generated"
            s = r["payload"]["output"]["sentence"]
            assert s["sentence_end"] is False and s["text"] == txt
        ws.send_json({"header": {"action": "finish-task"}})
        fin = ws.receive_json()
        assert fin["payload"]["output"]["sentence"]["sentence_end"] is True
        assert ws.receive_json()["header"]["event"] == "task-finished"


def test_openai_adapter_partial_revision_best_effort():
    """OpenAI best-effort：纯追加取后缀；无新增/修订(非追加) → 不发；final 后基准归零+item 递增。"""
    from app.api.compat.openai_ws_routes import OpenAIRealtimeAdapter
    a = OpenAIRealtimeAdapter()
    assert a.translate_partials({"text": "你好"})[0]["delta"] == "你好"
    assert a.translate_partials({"text": "你好世界"})[0]["delta"] == "世界"
    assert a.translate_partials({"text": "你好世界"}) == []      # 无新增 → 不发
    assert a.translate_partials({"text": "你们好"}) == []        # 修订(非纯追加) → best-effort 跳过
    assert a.translate_partials({"text": "你们好呀"}) == []
    assert a.translate_partials({"text": ""}) == []
    resumed, = a.translate_partials({"text": "你好世界！"})
    assert (resumed["delta"], resumed["item_id"]) == ("！", "item_0")
    committed, created, completed = a.translate_finals({"text": "你们好呀", "start": 0, "end": 1})
    assert committed["item_id"] == created["item"]["id"] == "item_0"
    assert (completed["transcript"], completed["item_id"]) == ("你们好呀", "item_0")
    nxt = a.translate_partials({"text": "早"})
    assert nxt[0]["delta"] == "早" and nxt[0]["item_id"] == "item_1"


def test_commit_failure_reported_without_another_frame(ws_app, monkeypatch):
    class FailedFlush(FakeSession):
        async def flush(self):
            raise RuntimeError("private details")
            yield

    monkeypatch.setattr(cfg, "STREAM_MAX_SESSION_SECONDS", 2)
    backend = FakeBackend(FailedFlush)
    with ws_app(backend).websocket_connect(OPENAI_WS) as ws:
        ws.receive_json()
        ws.send_json({"type": "input_audio_buffer.append", "audio": "AQA="})
        ws.send_json({"type": "input_audio_buffer.commit"})
        assert ws.receive_json()["type"] == "input_audio_buffer.committed"
        assert ws.receive_json()["type"] == "conversation.item.created"
        failure = ws.receive_json()
        assert failure["type"].endswith(".failed") and failure["item_id"] == "item_0"
        assert failure["error"]["code"] == "transcription_failed"
        assert "private details" not in str(failure)
    assert backend.released == 1


@pytest.mark.parametrize("path", [OPENAI_WS, DASHSCOPE_WS])
@pytest.mark.parametrize("overflow", [False, True])
def test_slow_consumer_released_on_disconnect_or_overflow(ws_app, monkeypatch, path, overflow):
    import asyncio
    import threading

    started = threading.Event()
    cancelled = threading.Event()

    class SlowSession(FakeSession):
        async def feed_audio(self, pcm):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
            yield

    monkeypatch.setattr(cfg, "STREAM_MAX_BACKLOG_BYTES", 4)
    backend = FakeBackend(SlowSession)
    with ws_app(backend).websocket_connect(path) as ws:
        def send_frame():
            if path == OPENAI_WS:
                ws.send_json({"type": "input_audio_buffer.append", "audio": "AAAAAA=="})
            else:
                ws.send_bytes(bytes(4))

        if path == OPENAI_WS:
            ws.receive_json()
        send_frame()
        assert started.wait(2)
        if overflow:
            send_frame()
            error = ws.receive_json()
            code = error["error"]["code"] if path == OPENAI_WS else error["header"]["error_code"]
            assert code == "backlog_overflow"
    assert cancelled.wait(2)
    assert backend.released == 1


def test_repeated_commits_during_slow_flush_preserve_audio_boundaries(ws_app):
    import asyncio
    import threading

    started = threading.Event()
    resume = threading.Event()
    calls = []

    class SlowFlush(FakeSession):
        async def flush(self):
            calls.append("commit")
            started.set()
            assert await asyncio.to_thread(resume.wait, 3)
            yield FINAL

        async def feed_audio(self, pcm):
            calls.append(pcm)
            if False:
                yield

    with ws_app(FakeBackend(SlowFlush)).websocket_connect(OPENAI_WS) as ws:
        ws.receive_json()
        commit = {"type": "input_audio_buffer.commit"}
        ws.send_json({"type": "input_audio_buffer.append", "audio": "YWI="})
        ws.send_json(commit)
        assert started.wait(2)
        for _ in range(32):
            ws.send_json(commit)
        ws.send_json({"type": "input_audio_buffer.append", "audio": "Y2Q="})
        ws.send_json(commit)
        ws.send_json({"type": "session.update"})
        resume.set()
        for seq in range(2):
            assert ws.receive_json()["item_id"] == f"item_{seq}"
            assert ws.receive_json()["item"]["id"] == f"item_{seq}"
            assert ws.receive_json()["transcript"] == FINAL["text"]
            if not seq:
                for _ in range(32):
                    assert ws.receive_json()["error"]["code"] == "input_audio_buffer_commit_empty"
        assert ws.receive_json()["type"] == "session.updated"
    assert calls == [b"ab", "commit", b"cd", "commit"]


def test_compat_disconnect_closes_upstream_before_releasing_slot(ws_app):
    from threading import Event

    released = Event()
    events = []

    class Session(FakePartialSession):
        async def aclose(self):
            events.append("close upstream")

    class Backend(FakeBackend):
        def release(self, session):
            events.append("release slot")
            released.set()

    with ws_app(Backend(session_factory=Session)).websocket_connect(OPENAI_WS) as ws:
        ws.receive_json()
        ws.send_json({"type": "input_audio_buffer.append", "audio": "AQA="})
        ws.receive_json()
        ws.close()
        assert released.wait(2)
    assert events == ["close upstream", "release slot"]


@pytest.mark.parametrize("path", [OPENAI_WS, DASHSCOPE_WS])
def test_native_warnings_are_not_translated_as_finals(ws_app, path):
    events = [
        {"type": "error", "code": "auxiliary_failed", "message": "private error", "fatal": False},
        dict(FINAL, warnings=["with_words", "diarize"]),
    ]
    backend = FakeBackend(session_factory=lambda: FakeSession(flush_finals=events))
    with ws_app(backend).websocket_connect(path) as ws:
        if path == OPENAI_WS:
            ws.receive_json()
            ws.send_json({"type": "session.update", "session": {}})
            ws.receive_json()
            ws.send_json({"type": "input_audio_buffer.append", "audio": "AQA="})
            ws.send_json({"type": "input_audio_buffer.commit"})
            assert ws.receive_json()["type"] == "input_audio_buffer.committed"
            assert ws.receive_json()["type"] == "conversation.item.created"
            frame = ws.receive_json()
            assert frame["item_id"] == "item_0" and frame["transcript"] == FINAL["text"]
        else:
            ws.send_json({"header": {"action": "run-task", "task_id": "task"}, "payload": {}})
            assert ws.receive_json()["header"]["event"] == "task-started"
            ws.send_json({"header": {"action": "finish-task", "task_id": "task"}})
            frame = ws.receive_json()
            sentence = frame["payload"]["output"]["sentence"]
            assert sentence["text"] == FINAL["text"] and sentence["sentence_id"] == 1
            assert ws.receive_json()["header"]["event"] == "task-finished"
        assert "warnings" not in str(frame) and "private" not in str(frame)


def test_paraformer_transcription_error_is_terminal(ws_app):
    from app.engines.asr_result import TranscriptionError
    from starlette.websockets import WebSocketDisconnect

    class Failed(FakeSession):
        async def feed_audio(self, pcm):
            raise TranscriptionError("private upstream detail")
            yield

    with ws_app(FakeBackend(Failed)).websocket_connect(DASHSCOPE_WS) as ws:
        ws.send_json({"header": {"action": "run-task", "task_id": "t1"}, "payload": {}})
        assert ws.receive_json()["header"]["event"] == "task-started"
        ws.send_bytes(bytes(4))
        error = ws.receive_json()
        assert error["header"]["event"] == "task-failed"
        assert "private" not in str(error)
        assert error["header"]["error_code"] == "internal"
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1011
