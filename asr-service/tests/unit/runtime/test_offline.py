"""同一装配下直接调用与任务执行的资源归属。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from app.offline import OfflineASR
from app.runtime.offline import OfflineBusy


def test_direct_is_independent_and_normalizes(monkeypatch, tmp_path):
    def forbidden(*a, **kw):
        pytest.fail("direct calls cannot start a web server, worker or task store")

    monkeypatch.setattr("fastapi.FastAPI", forbidden)
    monkeypatch.setattr("app.runtime.task_manager.TaskManager", forbidden)
    monkeypatch.setattr("app.runtime.task_store.TaskStore", forbidden)
    run = Mock(return_value={"segments": [], "full_text": ""})
    source = tmp_path / "input.wav"
    source.write_bytes(b"source")
    with OfflineASR(run, {"mode": "standard"}) as service:
        for language in ("zh", "zh-CN", "Chinese"):
            assert service.transcribe(source, language=language, with_words=False) == run.return_value
            assert run.call_args.kwargs["language"] == "Chinese"
            assert run.call_args.kwargs["options"] == {"with_words": False}
        for call in (service.submit, service.transcribe):
            with pytest.raises(ValueError):
                call(source, max_segment=31)
        assert run.call_count == 3
    assert source.read_bytes() == b"source"
    assert not (tmp_path / "tasks.db").exists()
    with pytest.raises(RuntimeError):
        service.transcribe(source)


@pytest.mark.parametrize("cancel", [False, True])
def test_direct_occupies_slot_queued_waits(tmp_path, cancel):
    started, release = Event(), Event()
    calls = []

    def run(path, **kwargs):
        calls.append(path)
        if path == "direct":
            started.set()
            assert release.wait(5)
        return {"full_text": path}

    with OfflineASR(run, {}) as service, ThreadPoolExecutor(1) as pool:
        direct = pool.submit(service.transcribe, "direct")
        assert started.wait(3)
        try:
            tid = service.submit("queued")
            assert service.tasks.wait_done(tid, 0.1) is None
            assert calls == ["direct"]
            if cancel:
                service.tasks.cancel_task(tid)
        finally:
            release.set()
        assert direct.result(3) == {"full_text": "direct"}
        task = service.tasks.wait_done(tid, 3)
        assert task["status"] == ("cancelled" if cancel else "completed")
        assert calls == (["direct"] if cancel else ["direct", "queued"])
        assert service.transcribe("next") == {"full_text": "next"}


def test_queued_occupies_slot_until_actual_exit(tmp_path):
    started, release = Event(), Event()
    source = tmp_path / "user.wav"
    source.touch()

    def run(path, *, progress_callback, cancelled, **kwargs):
        if Path(path) == source:
            progress_callback(0.25)
            started.set()
            assert release.wait(5)
            assert cancelled()
        return {"full_text": "done"}

    with OfflineASR(run, {}) as service:
        tid = service.submit(source)
        assert started.wait(3)
        try:
            assert service.tasks.get_task(tid)["progress"] == 0.25
            assert service.tasks.cancel_task(tid) == "processing"
            with pytest.raises(OfflineBusy):
                service.transcribe("busy")
            assert len(service.tasks.list_tasks()) == 1
        finally:
            release.set()
        assert service.tasks.wait_done(tid, 3)["status"] == "cancelled"
        assert service.transcribe("next")["full_text"] == "done"
        assert source.exists()


def test_direct_failure_releases_slot(tmp_path):
    source = tmp_path / "user.wav"
    source.touch()
    run = Mock(side_effect=[RuntimeError("inference"), {"full_text": "next"}])
    with OfflineASR(run, {}) as service:
        with pytest.raises(RuntimeError, match="inference"):
            service.transcribe(source)
        assert service.transcribe(source)["full_text"] == "next"
    assert source.exists()


@pytest.mark.parametrize("mode", ["standard", "remote", "vllm"])
def test_open_offline_loads_once_without_web_or_tasks(mode, monkeypatch, make_wav, tmp_path):
    from app import config as cfg
    from app.engines.asr_result import ASRResult, BackendCapabilities
    from app.offline import open_offline

    # 启动配置是进程级的，测试退出时还原所有原值。
    for key, value in vars(cfg).copy().items():
        if key.isupper():
            monkeypatch.setattr(cfg, key, value)

    def forbidden(*args, **kwargs):
        pytest.fail("direct mode must not initialize HTTP or task infrastructure")

    for path in ("fastapi.FastAPI", "app.runtime.task_manager.TaskManager",
                 "app.runtime.task_store.TaskStore"):
        monkeypatch.setattr(path, forbidden)
    monkeypatch.setattr("app.runtime.assembly.detect_device",
                        lambda: {"type": "cuda", "vram_gb": 24})
    engine = Mock(capabilities=BackendCapabilities(), is_remote=mode == "remote", aligner=None)
    engine.transcribe.return_value = ASRResult("你好。", "Chinese")
    provider = {
        "standard": "app.engines.qwen_asr_engine.QwenASREngine",
        "remote": "app.engines.remote_asr_engine.RemoteASREngine",
        "vllm": "app.engines.vllm_asr_engine.VLLMASREngine",
    }[mode]
    monkeypatch.setattr(provider, Mock(return_value=engine))
    vad = Mock()
    vad.detect.return_value = [(0, 2000)]
    monkeypatch.setattr("app.engines.vad_engine.VADEngine", Mock(return_value=vad))
    db = tmp_path / "test.db"
    with open_offline(["--no-config", "--serve-mode", mode, "--no-align",
                       "--enable-task-store", "--task-db-path", str(db)]) as service:
        assert service.capabilities["mode"] == mode
        for name in ("first.wav", "second.wav"):
            source = Path(make_wav(name=name))
            result = service.transcribe(source, language="zh-CN")
            assert result["full_text"] == "你好。" and source.exists()
        assert not db.exists()
        engine.load.assert_called_once()
        assert engine.transcribe.call_count == 2
        engine.unload.assert_not_called()
    service.close()
    engine.unload.assert_called_once()
    if mode != "vllm":
        vad.load.assert_called_once()
        vad.unload.assert_called_once()


@pytest.mark.parametrize("timeout", ["0", "-1"])
def test_sync_timeout_must_be_positive(timeout, monkeypatch):
    from app import config as cfg
    from app.offline import open_offline

    monkeypatch.setattr(cfg, "MAX_SEGMENT_DURATION", cfg.MAX_SEGMENT_DURATION)
    monkeypatch.setattr(cfg, "MODEL_SOURCE", cfg.MODEL_SOURCE)
    monkeypatch.setattr(cfg, "CONFIG_FILE", cfg.CONFIG_FILE)
    with pytest.raises(ValueError, match="sync_timeout"):
        open_offline(["--no-config", "--sync-timeout", timeout])


def test_shutdown_does_not_unload_inflight_inference():
    from contextlib import ExitStack

    started, release, unloaded = Event(), Event(), Event()

    def run(path, **kwargs):
        started.set()
        assert release.wait(5)
        assert not unloaded.is_set()

    resources = ExitStack()
    resources.callback(unloaded.set)
    service = OfflineASR(run, {}, resources=resources)
    with ThreadPoolExecutor(2) as pool:
        direct = pool.submit(service.transcribe, "first.wav")
        assert started.wait(2)
        close = pool.submit(service.close)
        try:
            assert not unloaded.wait(0.1)
        finally:
            release.set()
        direct.result(2)
        close.result(2)
        assert unloaded.is_set()


def test_close_waits_for_task_finalization_before_closing_store(monkeypatch):
    from types import SimpleNamespace

    started, release = Event(), Event()
    store = Mock()
    monkeypatch.setattr("app.offline._open_task_store", lambda args: store)

    def run(path, **kwargs):
        started.set()
        assert release.wait(3)

    service = OfflineASR(run, {}, args=SimpleNamespace(enable_task_store=True))
    service.submit("input.wav")
    assert started.wait(2)
    manager = service.tasks
    join = manager._worker_thread.join

    def delayed_join(timeout=None):
        # 有限等待到期时推理仍未返回。无需让测试实际等待 5 秒。
        release.set()
        join(timeout=None if timeout is None else 0)

    monkeypatch.setattr(manager._worker_thread, "join", delayed_join)
    service.close()
    service.close()
    assert not manager._worker_thread.is_alive()
    assert [call[0] for call in store.method_calls][-2:] == ["finalize_task", "close"]
    store.close.assert_called_once()
