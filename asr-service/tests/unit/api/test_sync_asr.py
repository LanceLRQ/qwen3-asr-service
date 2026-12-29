import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, Request, UploadFile

from app.api import routes
from app.engines.remote_asr_engine import RemoteASRError
from app.runtime.offline import OfflineRunner
from app.runtime.task_manager import offline_processor
from app.runtime.task_store import TaskStore
from tests.conftest import wait_for


FILES = {"file": ("speech.wav", b"audio", "audio/wav")}
SYNC = "/v2/asr/sync"
AUTH = {"Authorization": "Bearer key"}
RESULT = {"full_text": "你好", "segments": [{"start": 0.1, "end": 1.5, "text": "你好"}],
          "language": "Chinese", "warnings": ["with_words"]}


@pytest.fixture
def service(monkeypatch, make_client, tmp_path):
    run = Mock(return_value=RESULT)
    monkeypatch.setattr(routes.cfg, "API_KEY", "key")
    client = make_client(service_info={"status": "ready", "device": "cpu"})
    manager = Mock()
    runner = OfflineRunner(run)
    routes.init_routes(manager, runner=runner)
    with client:
        client.headers.update(AUTH)
        yield client, run, runner
    manager.submit.assert_not_called()
    assert not list((tmp_path / "uploads").glob("*"))


def test_sync_matches_async_without_persisting(service, tmp_path, tm_factory):
    client, run, runner = service
    store = TaskStore(str(tmp_path / "tasks.db"))
    manager = tm_factory(store=store)
    manager.set_processor(offline_processor(manager, runner.queued))
    manager.start()
    routes.init_routes(manager, store, runner=runner)
    options = dict(with_words=True, with_punc=False, diarize=True, max_segment=30,
                   speaker_id_threshold=0, speaker_id_margin=1, return_speaker_id=True,
                   scene_preset="meeting")
    data = dict(language="zh-CN", identify_speakers=True, **options)

    def counts():
        return (client.get("/v2/tasks").json()["total"],
                store._conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])

    try:
        assert counts() == (0, 0)
        response = client.post(SYNC, files=FILES, data=data)
        assert response.status_code == 200 and response.json() == RESULT
        assert counts() == (0, 0)
        tid = client.post("/v2/asr", files=FILES, data=data).json()["task_id"]
        assert manager.wait_done(tid, timeout=5)["result"] == RESULT
        assert counts() == (1, 1)
        assert run.call_count == 2
        for call in run.call_args_list:
            assert call.kwargs["language"] == "Chinese"
            assert call.kwargs["identify_speakers"] is True
            assert call.kwargs["options"] == options
    finally:
        store.close()


def test_only_v2_and_authorized_valid_requests(service, monkeypatch):
    client, run, _ = service
    assert client.post("/v1/asr/sync", files=FILES).status_code in (404, 405)
    assert client.post(SYNC, files=FILES, headers={"Authorization": "Bearer bad"}).status_code == 401
    assert client.post(SYNC, files={"file": ("bad.txt", b"x")}).status_code == 400
    for url in ("/v1/asr", "/v2/asr", SYNC):
        assert client.post(url, files=FILES, data={"speaker_id_threshold": 2}).status_code == 400
        assert client.post(url, files=FILES, data={"max_segment": "bad"}).status_code == 422
    monkeypatch.setattr(routes, "MAX_AUDIO_FILE_SIZE", 0)
    assert client.post(SYNC, files=FILES).status_code == 413
    run.assert_not_called()


@pytest.mark.parametrize("error, status", [
    (RemoteASRError, 502), (ValueError, 400), (RuntimeError, 500),
])
def test_failed_inference_is_sanitized_and_releases_slot(service, error, status, caplog):
    client, run, _ = service
    run.side_effect = error("secret-key private-detail")
    response = client.post(SYNC, files=FILES)
    assert response.status_code == status
    for private in ("secret-key", "private-detail"):
        assert private not in response.text and private not in caplog.text
    run.side_effect = None
    assert client.post(SYNC, files=FILES).json() == RESULT


def test_busy_task_rejects_before_dispatch_to_default_pool(service, monkeypatch):
    client, run, runner = service
    entered, release = Event(), Event()

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(5)

    def no_dispatch(*args, **kwargs):
        pytest.fail("资源已占用时不应等待默认线程池")

    run.side_effect = slow
    with ThreadPoolExecutor() as pool:
        task = pool.submit(runner.queued, "queued.wav", cancelled=lambda: False)
        try:
            assert entered.wait(2)
            with monkeypatch.context() as patch:
                patch.setattr(asyncio.BaseEventLoop, "run_in_executor", no_dispatch)
                assert client.post(SYNC, files={"file": ("bad.txt", b"x")}).status_code == 400
                assert client.post(SYNC, files=FILES).status_code == 503
        finally:
            release.set()
        task.result(timeout=2)


async def test_disconnect_before_dispatch_never_runs(service):
    _, run, _ = service

    async def disconnect():
        return {"type": "http.disconnect"}

    request = Request({"type": "http"}, receive=disconnect)
    with pytest.raises(HTTPException) as error:
        await routes.sync_asr(request, UploadFile(BytesIO(b"audio"), filename="a.wav"), {})
    assert error.value.status_code == 499
    run.assert_not_called()


async def test_disconnect_while_waiting_for_thread_never_starts_inference(service, monkeypatch):
    _, run, _ = service
    loop = asyncio.get_running_loop()
    messages = asyncio.Queue()
    pending = loop.create_future()
    queued = []

    def dispatch(executor, work):
        queued.append(work)
        messages.put_nowait({"type": "http.disconnect"})
        return pending

    monkeypatch.setattr(loop, "run_in_executor", dispatch)
    request = Request({"type": "http"}, receive=messages.get)
    with pytest.raises(HTTPException) as error:
        await routes.sync_asr(request, UploadFile(BytesIO(b"audio"), filename="a.wav"), {})
    assert error.value.status_code == 499
    work, = queued
    pending.set_result(work())
    run.assert_not_called()


@pytest.mark.parametrize("cause", ["success", "timeout", "disconnect"])
def test_slow_inference_owns_file_and_slot_until_exit(service, monkeypatch, cause):
    client, run, _ = service
    entered, release = Event(), Event()

    def slow(audio_path, **kwargs):
        entered.set()
        assert release.wait(5)
        return RESULT

    run.side_effect = slow
    if cause == "timeout":
        monkeypatch.setattr(routes.cfg, "SYNC_TIMEOUT", 0.2)
    elif cause == "disconnect":
        original = Request.receive.fget

        async def disconnect():
            assert await asyncio.to_thread(entered.wait, 2)
            return {"type": "http.disconnect"}

        monkeypatch.setattr(Request, "receive", property(
            lambda req: disconnect if "x-disconnect" in req.headers else original(req)))

    with ThreadPoolExecutor() as pool:
        response = pool.submit(client.post, SYNC, files=FILES, headers={"x-disconnect": "1"})
        try:
            assert entered.wait(2)
            path = Path(run.call_args.args[0])
            cancelled = run.call_args.kwargs["cancelled"]
            assert client.get("/v2/health").status_code == 200
            if cause == "success":
                assert not response.done() and not cancelled()
            else:
                assert response.result(timeout=2).status_code == (504 if cause == "timeout" else 499)
                assert cancelled()
            assert path.read_bytes() == b"audio"
            assert client.post(SYNC, files=FILES).status_code == 503
            assert path.exists() and run.call_count == 1
        finally:
            release.set()
        if cause == "success":
            assert response.result(timeout=2).json() == RESULT
    assert wait_for(lambda: not path.exists())
    run.side_effect = None
    assert client.post(SYNC, files=FILES).json() == RESULT
