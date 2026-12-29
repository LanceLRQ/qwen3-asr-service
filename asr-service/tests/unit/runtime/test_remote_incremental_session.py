import asyncio
import base64
import random
from unittest.mock import Mock

import httpx
import numpy as np
import pytest

from app.engines.remote_asr_engine import RemoteASRError
from app.runtime.remote_stream_session import RemoteStreamBackend


VOICE = np.full(1600, 8192, dtype="<i2").tobytes()


async def collect(events):
    return [event async for event in events]


@pytest.fixture
def vad():
    # 只确认测试语音，白噪声越过能量门限仍需等待判定。
    engine = Mock()
    engine.create_session.return_value.feed.side_effect = (
        lambda pcm: [{"type": "start", "start": 0}] if np.any(pcm > .08) else [])
    engine.create_session.return_value.flush.return_value = []
    return engine


@pytest.fixture
def demo(monkeypatch, vad):
    calls = []
    replies = {}
    client = httpx.AsyncClient

    async def handler(request):
        action = request.url.path.removeprefix("/demo/api/")
        assert request.method == "POST"
        calls.append((action, request.url.params.get("session_id"), request.content))
        if action in replies:
            return await replies[action](request)
        if action == "start":
            return httpx.Response(200, json={"session_id": "upstream"})
        if action == "chunk":
            assert request.headers["content-type"] == "application/octet-stream"
        return httpx.Response(200, json={"language": "English", "text": action})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(
        transport=httpx.MockTransport(handler), **kw))
    backend = RemoteStreamBackend("http://demo/demo/", 1, vad_engine=vad,
                                  max_sessions=8, max_utterance_sec=1)
    return backend, calls, replies


@pytest.mark.parametrize("packet_ms", [100, 650, 1300])
async def test_noise_never_opens_upstream_or_consumes_segment_id(demo, packet_ms):
    backend, calls, _ = demo
    session = backend.create_session("ws")
    rng = random.Random(103)
    noise = np.fromiter((rng.randint(-1600, 1600) for _ in range(80000)), "<i2").tobytes()
    try:
        session.configure({"emit_vad_events": True})
        for pos in range(0, len(noise), packet_ms * 32):
            assert not await collect(session.feed_audio(noise[pos:pos + packet_ms * 32]))
        assert not await collect(session.flush())
        assert not await collect(session.feed_audio(noise[:3200] + bytes(800 * 32)))
        assert not calls and not session.has_pending_audio
        start, partial = await collect(session.feed_audio(VOICE))
        assert start == {"type": "vad_start", "start": 5900}
        assert partial["seg_id"] == 0
        end, final = await collect(session.flush())
        assert end["end"] == final["end"] == 6000
        assert [op for op, _, _ in calls] == ["start", "chunk", "finish"]
    finally:
        await session.aclose()


@pytest.mark.parametrize("only_on_flush", [False, True])
async def test_delayed_vad_replays_onset_once_and_keeps_clock(demo, vad, only_on_flush):
    backend, calls, _ = demo
    detector = vad.create_session.return_value
    detected = [{"type": "complete", "start": 700, "end": 900}]
    detector.feed.side_effect = [[], [] if only_on_flush else detected]
    detector.flush.return_value = detected
    session = backend.create_session("ws")
    try:
        session.configure({"emit_vad_events": True})
        noise = np.full(1600, 1000, dtype="<i2").tobytes()
        assert not await collect(session.feed_audio(noise * 7 + VOICE))
        assert not calls and session.has_pending_audio
        with pytest.raises(ValueError):
            session.configure({"audio_fs": 8000})
        events = await collect(session.feed_audio(VOICE))
        if only_on_flush:
            assert not calls and not events
        events += await collect(session.flush())
        assert events[0] == {"type": "vad_start", "start": 500}
        assert events[-2] == {"type": "vad_end", "start": 500, "end": 900}
        assert events[-1]["type"] == "final" and events[-1]["seg_id"] == 0
        assert not session.has_pending_audio and not await collect(session.flush())
        assert [op for op, _, _ in calls] == ["start", "chunk", "finish"]
        np.testing.assert_array_equal(np.frombuffer(calls[1][2], "<f4"),
                                      np.frombuffer(noise * 2 + VOICE * 2, "<i2") / 32768)
    finally:
        await session.aclose()
    detector.close.assert_called_once()


async def test_high_level_is_limited_only_for_vad(demo, vad):
    backend, calls, _ = demo
    detector = vad.create_session.return_value
    session = backend.create_session("ws")
    try:
        loud = np.random.default_rng(103).integers(-30000, 30000, size=3200, dtype="<i2")
        detector.feed.side_effect = lambda x: [{"type": "start", "start": 0}] if x.std() > .2 else []
        assert not await collect(session.feed_audio(loud.tobytes()))
        assert not await collect(session.flush())
        assert not calls
        detector.feed.side_effect = None
        detector.feed.return_value = [{"type": "start", "start": 0}]
        await collect(session.feed_audio(VOICE))
        await collect(session.flush())
        assert np.max(detector.feed.call_args.args[0]) < .25
        np.testing.assert_array_equal(np.frombuffer(calls[1][2], "<f4"), np.full(1600, .25))
    finally:
        await session.aclose()


async def test_unconfirmed_tiny_packet_does_not_flush_short_fsmn_input(demo, vad):
    backend, calls, _ = demo
    session = backend.create_session("ws")
    try:
        assert not await collect(session.feed_audio(np.full(320, 1000, dtype="<i2").tobytes()))
        assert not await collect(session.flush())
        vad.create_session.return_value.flush.assert_not_called()
        assert not calls and not session.has_pending_audio
    finally:
        await session.aclose()


def test_noise_protocols_only_acknowledge_explicit_commits(demo, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import ws_routes
    from app.api.compat import ws_bridge
    from app.api.compat.dashscope_ws_routes import build_dashscope_ws_router
    from app.api.compat.openai_ws_routes import build_openai_ws_router

    backend, calls, _ = demo
    monkeypatch.setattr("app.config.API_KEY", "")
    monkeypatch.setattr(ws_routes, "_backend", backend)
    monkeypatch.setattr(ws_bridge, "_backend", backend)
    app = FastAPI()
    app.include_router(ws_routes.ws_router_stream)
    app.include_router(build_openai_ws_router())
    app.include_router(build_dashscope_ws_router())
    client = TestClient(app)
    noise = np.random.default_rng(103).integers(-1600, 1600, size=8000, dtype="<i2").tobytes()
    with client.websocket_connect("/v2/asr/stream") as ws:
        assert ws.receive_json()["type"] == "session.created"
        ws.send_json({"type": "start", "audio_fs": 16000})
        ws.send_bytes(noise)
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["type"] == "session.closed"
    with client.websocket_connect("/compat/dashscope/api-ws/v1/inference") as ws:
        ws.send_json({"header": {"action": "run-task", "task_id": "n"}})
        assert ws.receive_json()["header"]["event"] == "task-started"
        ws.send_bytes(noise)
        ws.send_json({"header": {"action": "finish-task", "task_id": "n"}})
        assert ws.receive_json()["header"]["event"] == "task-finished"
    for qwen, manual in [(False, False), (True, False), (True, True)]:
        path = "/compat/dashscope/api-ws/v1/realtime" if qwen else "/compat/openai/v1/realtime"
        with client.websocket_connect(path) as ws:
            assert ws.receive_json()["type"] == "session.created"
            params = {"sample_rate": 16000} if qwen else {"audio": {"input": {"format": {"rate": 16000}}}}
            if manual:
                params["turn_detection"] = None
            ws.send_json({"type": "session.update", "session": params})
            assert ws.receive_json()["type"] == "session.updated"
            ws.send_json({"type": "input_audio_buffer.append", "audio": base64.b64encode(noise).decode()})
            if not qwen or manual:
                ws.send_json({"type": "input_audio_buffer.commit"})
                assert ws.receive_json()["type"] == "input_audio_buffer.committed"
                assert ws.receive_json()["type"] == "conversation.item.created"
                done = ws.receive_json()
                assert done["type"].endswith(".completed") and done["transcript"] == ""
            if qwen:
                ws.send_json({"type": "session.finish"})
                assert ws.receive_json()["type"] == "session.finished"
    assert not calls


async def test_pending_detection_closed_on_disconnect_without_remote_call(demo, vad):
    backend, calls, _ = demo
    detector = vad.create_session.return_value
    detector.feed.side_effect = None
    detector.feed.return_value = []
    session = backend.create_session("ws")
    assert not await collect(session.feed_audio(VOICE))
    await session.aclose()
    detector.close.assert_called_once()
    assert not calls


async def test_detector_failure_does_not_fall_back_to_energy(demo, vad):
    backend, calls, _ = demo
    detector = vad.create_session.return_value
    detector.feed.side_effect = RuntimeError("private detail")
    session = backend.create_session("ws")
    try:
        with pytest.raises(RemoteASRError) as exc:
            await collect(session.feed_audio(VOICE))
        assert "private detail" not in str(exc.value)
        assert not calls
    finally:
        await session.aclose()
    detector.close.assert_called_once()


async def test_wire_endpoint_flush_and_reconfigure(demo):
    backend, calls, _ = demo
    assert backend.mode == "remote" and backend.backend == "remote-qwen-streaming"
    assert {k: v for k, v in backend.capabilities.items() if k != "features"} == {
        "partial_results": True, "languages_auto": True, "language_hint": False, "word_timestamps": False,
        "speaker_labels": False, "output_toggles": False,
        "chunk_size_tunable": False, "scene_preset_tunable": False,
    }
    features = backend.capabilities["features"]
    assert features["partial_results"]["native"] and not features["word_timestamps"]["native"]
    assert features["vad"]["auxiliary"] == "fsmn+energy"
    assert await backend.acquire() and not await backend.acquire()
    session = backend.create_session("ws")
    assert session.configure({"with_words": False, "diarize": False, "with_punc": False}) == ["with_punc"]
    assert session.configure({}) == []
    assert await collect(session.feed_audio(bytes(3200))) == []
    assert await collect(session.feed_audio(VOICE)) == [{"type": "partial", "seg_id": 0, "text": "chunk"}]
    assert session.configure({"audio_fs": 16000}) == []
    with pytest.raises(ValueError):
        session.configure({"audio_fs": 8000})
    assert await collect(session.feed_audio(VOICE)) == []
    final, = await collect(session.feed_audio(bytes(25600)))
    assert final == dict(type="final", text="finish", seg_id=0, start=100, end=1100)
    assert await collect(session.flush()) == []
    assert [name for name, _, _ in calls] == ["start", "chunk", "chunk", "chunk", "finish"]
    assert all(sid == "upstream" for _, sid, _ in calls[1:])
    np.testing.assert_array_equal(np.frombuffer(calls[1][2], "<f4"), np.full(1600, .25))
    for seg in (1, 2):
        partial, = await collect(session.feed_audio(VOICE))
        assert partial["seg_id"] == seg
        assert len(await collect(session.flush())) == 1
        call_count = len(calls)
        assert await collect(session.flush()) == []
        assert len(calls) == call_count
    assert "language" in session.configure({"audio_fs": 8000, "language": "en"})
    await collect(session.feed_audio(VOICE))
    assert len(calls[-1][2]) == 3200 * 4
    await session.aclose()
    await session.aclose()
    assert calls[-1][0] == "finish"
    backend.release(session)
    assert await backend.acquire()


async def test_long_frame_split_without_replay(demo):
    backend, calls, _ = demo
    session = backend.create_session("ws")
    events = await collect(session.feed_audio(VOICE * 21))
    events += await collect(session.flush())
    assert [e["end"] for e in events if e["type"] == "final"] == [1000, 2000, 2100]
    assert sum(len(body) for op, _, body in calls if op == "chunk") == 21 * 1600 * 4
    await session.aclose()


async def test_packet_with_pause_preserves_short_second_turn(demo):
    backend, calls, _ = demo
    session = backend.create_session("ws")
    try:
        session.configure({"emit_vad_events": True, "max_end_silence_ms": 400})
        # 一个包内含两句。第二句很短，不能被整包平均能量吞掉，也不能重复发送。
        first = VOICE + bytes(400 * 32)
        tail = VOICE[:20 * 32]
        events = await collect(session.feed_audio(first + bytes(100 * 32) + tail))
        assert session.has_pending_audio
        events += await collect(session.flush())
        assert [(e["type"], e.get("end", e.get("start"))) for e in events if e["type"] != "partial"] == [
            ("vad_start", 0), ("vad_end", 500), ("final", 500),
            ("vad_start", 600), ("vad_end", 620), ("final", 620),
        ]
        assert [op for op, _, _ in calls] == ["start", "chunk", "finish"] * 2
        for body, pcm in ((calls[1][2], first), (calls[4][2], tail)):
            np.testing.assert_array_equal(np.frombuffer(body, "<f4"), np.frombuffer(pcm, "<i2") / 32768)
    finally:
        await session.aclose()


async def test_quiet_onset_bounded_and_never_replayed_across_commit(demo):
    backend, calls, _ = demo
    session = backend.create_session("ws")
    quiet = np.full(1600, 10, dtype="<i2").tobytes()
    try:
        assert not await collect(session.feed_audio(quiet * 3))
        assert not calls and not session.has_pending_audio
        await collect(session.feed_audio(VOICE))
        final, = await collect(session.flush())
        assert (final["start"], final["end"]) == (100, 400)
        np.testing.assert_array_equal(np.frombuffer(calls[1][2], "<f4"),
                                      np.frombuffer(quiet * 2 + VOICE, "<i2") / 32768)
        assert not await collect(session.feed_audio(quiet))
        assert not await collect(session.flush())
        await collect(session.feed_audio(VOICE))
        final, = await collect(session.flush())
        assert (final["start"], final["end"]) == (500, 600)
        assert len(calls[4][2]) == 1600 * 4
    finally:
        await session.aclose()


@pytest.mark.parametrize("action", ["start", "chunk", "finish"])
async def test_lost_response_is_terminal_and_never_replayed(demo, action):
    backend, calls, replies = demo
    async def fail(request):
        raise httpx.ReadTimeout("lost")
    replies[action] = fail
    session = backend.create_session("ws")
    with pytest.raises(RemoteASRError):
        await collect(session.feed_audio(VOICE))
        await collect(session.flush())
    with pytest.raises(RemoteASRError):
        await collect(session.feed_audio(VOICE))
    await session.aclose()
    await session.aclose()
    expected = ["start"] if action == "start" else ["start", "chunk", "finish"]
    assert [op for op, _, _ in calls] == expected


@pytest.mark.parametrize("action", ["start", "chunk", "finish"])
async def test_abort_drains_request_then_finishes_once(demo, action):
    backend, calls, replies = demo
    entered, resume = asyncio.Event(), asyncio.Event()
    async def delayed(request):
        entered.set()
        await resume.wait()
        return httpx.Response(200, json={"session_id": "upstream", "text": "ok"})
    replies[action] = delayed
    session = backend.create_session("ws")
    async def send():
        await collect(session.feed_audio(VOICE))
        await collect(session.flush())
    task = asyncio.create_task(send())
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    close = asyncio.create_task(session.aclose())
    await asyncio.sleep(0)
    assert not close.done()
    resume.set()
    await asyncio.wait_for(close, 1)
    assert [op for op, _, _ in calls] == (["start", "finish"] if action == "start"
                                          else ["start", "chunk", "finish"])


async def test_request_deadline_without_asyncio_timeout(demo, monkeypatch, vad):
    _, calls, replies = demo
    monkeypatch.delattr(asyncio, "timeout", raising=False)

    async def stall(request):
        await asyncio.Event().wait()

    replies["start"] = stall
    backend = RemoteStreamBackend("http://demo/demo/", 0.05, vad_engine=vad,
                                  max_sessions=1, max_utterance_sec=1)
    session = backend.create_session("ws")
    with pytest.raises(RemoteASRError, match="start"):
        await asyncio.wait_for(collect(session.feed_audio(VOICE)), 1)
    await session.aclose()
    assert [op for op, _, _ in calls] == ["start"]


async def test_empty_revision_clears_previously_visible_partial(demo):
    backend, _, replies = demo
    snapshots = iter(["", "今天", ""])

    async def chunk(request):
        return httpx.Response(200, json={"text": next(snapshots)})

    replies["chunk"] = chunk
    session = backend.create_session("ws")
    try:
        assert await collect(session.feed_audio(VOICE)) == []
        assert await collect(session.feed_audio(VOICE)) == [dict(type="partial", seg_id=0, text="今天")]
        assert await collect(session.feed_audio(VOICE)) == [dict(type="partial", seg_id=0, text="")]
    finally:
        await session.aclose()


async def test_compat_turns_preserve_tail_without_partial_and_commit_once(demo):
    backend, calls, replies = demo
    session = backend.create_session("ws")

    async def silent_chunk(request):
        return httpx.Response(200, json={"text": ""})

    replies["chunk"] = silent_chunk
    try:
        assert session.configure({"emit_vad_events": True, "max_end_silence_ms": 400,
                                  "language": "en"}) == ["language"]
        assert not session.has_pending_audio
        first = await collect(session.feed_audio(VOICE * 11))
        assert [event["type"] for event in first] == ["vad_start", "vad_end", "final", "vad_start"]
        assert first[1]["end"] == first[3]["start"] == 1000
        assert session.has_pending_audio
        assert not await collect(session.feed_audio(bytes(3200 * 3)))
        end, final = await collect(session.feed_audio(bytes(3200)))
        assert end == {"type": "vad_end", "start": 1000, "end": 1500}
        assert final["end"] == 1500 and final["seg_id"] == 1
        assert not session.has_pending_audio
        assert not await collect(session.flush())
        assert (await collect(session.feed_audio(VOICE)))[0]["start"] == 1500
        assert [f["type"] for f in await collect(session.flush())] == ["vad_end", "final"]
        assert not session.has_pending_audio
    finally:
        await session.aclose()
    assert [op for op, _, _ in calls].count("finish") == 3


async def test_vad_end_precedes_failed_upstream_finish(demo):
    backend, _, replies = demo

    async def fail(request):
        return httpx.Response(500)

    replies["finish"] = fail
    session = backend.create_session("ws")
    try:
        session.configure({"emit_vad_events": True})
        frames = []
        with pytest.raises(RemoteASRError):
            async for frame in session.feed_audio(VOICE * 10):
                frames.append(frame["type"])
        assert frames == ["vad_start", "partial", "vad_end"]
    finally:
        await session.aclose()
