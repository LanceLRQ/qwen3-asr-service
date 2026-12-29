"""v2 历史契约。只使用临时库和未启动工作线程的任务管理器。"""
import pytest

from app import config as cfg
from app.api import routes
from app.runtime.task_manager import TaskManager
from app.runtime.task_store import TaskStore


@pytest.fixture
def history(tmp_path, make_client, monkeypatch):
    monkeypatch.setattr(cfg, "API_KEY", "")
    store = TaskStore(str(tmp_path / "tasks.db"), retention_days=0)
    manager = TaskManager(store=store)
    with make_client(task_manager=manager, task_store=store) as client:
        yield client, manager, store
    manager.shutdown()
    store.close()


def archive(store, task_id, *, status="completed", filename="会议.wav", created="2026-01-01T00:00:00"):
    task = dict(task_id=task_id, created_at=created, status=status, wav_name=filename,
                finished_at=created, progress=1.0, result={"full_text": "仅详情可读"})
    store.insert_task(task)
    store.finalize_task(task)
    return task


def test_history_pages_deduplicate_before_filter_and_limit(history):
    client, manager, store = history
    for i in range(50):
        task = archive(store, f"t{i:02}", status="failed" if i == 1 else "completed",
                       filename="Straße_%.WAV" if i == 1 else "会议.wav",
                       created="2026-01-02T00:00:00" if i == 0 else "2026-01-01T00:00:00")
        if i in (0, 47, 48, 49):
            manager._tasks[task["task_id"]] = dict(task, wav_name="改名.wav")
    manager._tasks["t48"].update(status="processing", finished_at=None)
    manager._tasks["t50"] = dict(task, task_id="t50", wav_name=None)

    params = {"history": True, "paged": True, "limit": 50}
    first = client.get("/v2/tasks", params=params).json()
    assert first["total"] == len(first["tasks"]) == 50
    assert first["next_cursor"]
    second = client.get("/v2/tasks", params=dict(params, cursor=first["next_cursor"])).json()
    assert second["total"] == len(second["tasks"]) == 1
    assert second["next_cursor"] is None
    rows = first["tasks"] + second["tasks"]
    assert [t["task_id"] for t in rows] == ["t00"] + [f"t{i:02}" for i in range(50, 0, -1)]
    assert all(t["can_delete"] == (t["task_id"] not in manager._tasks) for t in rows)
    assert all("result" not in t and "file_path" not in t for t in rows)

    filtered = client.get("/v2/tasks", params=dict(params, status="failed", filename="STRASSE_%")).json()
    assert filtered == second
    assert client.get("/v2/tasks", params=dict(params, filename="会议_%")).json()["total"] == 0
    # 头四条匹配的库记录在内存已改名，不能挤掉首条真正匹配项或后续游标。
    renamed = client.get("/v2/tasks", params=dict(params, filename="会议", limit=1)).json()
    assert renamed["tasks"][0]["task_id"] == "t46" and renamed["next_cursor"]
    completed = client.get("/v2/tasks", params=dict(params, status="completed")).json()
    assert completed["total"] == 49
    assert "t48" not in {t["task_id"] for t in completed["tasks"]}
    active = client.get("/v2/tasks", params=dict(params, status="processing", filename="改名")).json()
    assert [t["task_id"] for t in active["tasks"]] == ["t48"]


def test_paging_without_persistence_and_legacy_total(tm_factory, make_client, monkeypatch):
    monkeypatch.setattr(cfg, "API_KEY", "")
    manager = tm_factory()
    for name in ("first.wav", "second.wav", "third.wav"):
        manager.submit("unused", wav_name=name)
    client = make_client(task_manager=manager)
    params = {"history": True, "limit": 1}
    old = client.get("/v1/tasks", params=params).json()
    assert old == client.get("/v2/tasks", params=params).json()
    assert old["total"] == 3 and "next_cursor" not in old
    assert all("can_delete" not in task for task in old["tasks"])
    page = client.get("/v2/tasks", params=dict(params, paged=True)).json()
    assert page["total"] == 1 and page["next_cursor"]
    assert not page["tasks"][0]["can_delete"]
    policy = client.get("/v2/policy").json()
    assert policy["task_persistence"] is False and policy["task_retention_days"] is None


@pytest.mark.parametrize("params", [{"cursor": "bad"}, {"cursor": "2026-01-01T00:00:00|"},
                                    {"cursor": "2026-01-01T00:00:00|x|y"}, {"limit": 0}, {"limit": -1},
                                    {"limit": 501}, {"limit": 2**63 - 1}])
def test_invalid_page(history, params):
    client, _, _ = history
    assert client.get("/v2/tasks", params=dict(params, history=True, paged=True)).status_code == 422


def test_cancel_does_not_delete_after_memory_expiry(history):
    client, manager, store = history
    task_id = manager.submit("unused")
    url = f"/v2/tasks/{task_id}"
    assert client.delete(url + "?intent=delete").status_code == 409
    assert manager.get_task(task_id)["status"] == "pending"
    assert client.delete(url + "?intent=cancel").json()["status"] == "cancelled"
    assert client.delete(url + "?intent=delete").status_code == 409
    assert client.delete(url + "?intent=cancel").json()["status"] == "already_cancelled"
    manager.get_task(task_id)["finished_at"] = "2000-01-01T00:00:00"
    manager._cleanup_expired_tasks()
    assert manager.get_task(task_id) is None
    assert client.delete(url + "?intent=cancel").json()["status"] == "already_cancelled"
    assert store.get_status(task_id) == "cancelled"
    assert client.delete(url + "?intent=delete").json()["status"] == "deleted"
    assert client.delete(url + "?intent=delete").json()["status"] == "not_found"
    assert client.delete(url + "?intent=cancel").json()["status"] == "not_found"


def test_processing_cancel_and_terminal_recheck(history):
    client, manager, store = history
    task_id = manager.submit("unused")
    url = f"/v2/tasks/{task_id}"
    task = manager.get_task(task_id)
    task["status"] = "processing"
    assert client.delete(url + "?intent=delete").status_code == 409
    assert not manager.is_cancelled(task_id)
    assert client.delete(url + "?intent=cancel").json()["status"] == "cancelled"
    assert manager.is_cancelled(task_id)
    task.update(status="completed", finished_at="2026-01-01T00:00:00")
    store.finalize_task(task)
    assert client.delete(url + "?intent=cancel").json()["status"] == "already_completed"
    assert client.delete(url + "?intent=delete").status_code == 409
    assert store.get_status(task_id) == "completed"


def test_delete_checks_database_state_at_write(history, monkeypatch):
    client, _, store = history
    archive(store, "x")
    assert client.get("/v2/tasks?history=true&paged=true").json()["tasks"][0]["can_delete"]
    delete_task = store.delete_task

    def change_before_write(task_id, **kwargs):
        store.update_status(task_id, "processing")
        return delete_task(task_id, **kwargs)

    monkeypatch.setattr(store, "delete_task", change_before_write)
    assert client.delete("/v2/tasks/x?intent=delete").status_code == 409
    assert client.delete("/v2/tasks/x?intent=cancel").status_code == 409
    assert store.get_status("x") == "processing"
    assert client.get("/v2/tasks?history=true&paged=true").json()["tasks"] == []


@pytest.mark.parametrize("prefix", ["/v1", "/v2"])
def test_legacy_list_and_delete_keep_wire_contract(history, prefix):
    client, _, store = history
    archive(store, "old")
    archive(store, "new", created="2026-01-02T00:00:00")
    body = client.get(prefix + "/tasks?history=true&limit=1").json()
    assert set(body) == {"tasks", "total"} and body["total"] == 1
    assert body["tasks"][0]["task_id"] == "new" and "can_delete" not in body["tasks"][0]
    assert client.delete(prefix + "/tasks/new").json()["status"] == "deleted"
    assert client.delete(prefix + "/tasks/new").json()["status"] == "not_found"
    assert store.get_status("old") == "completed"


def test_restart_cleanup_and_detail(history):
    client, _, store = history
    archive(store, "done", created="9999-01-01T00:00:00")
    archive(store, "old", created="2000-01-01T00:00:00")
    store.insert_task(dict(task_id="unfinished", status="processing", created_at="2000-01-01T00:00:00"))
    assert store.close_dangling() == 1
    store.retention_days = 3
    assert store.cleanup_expired() == 1
    assert client.get("/v2/policy").json()["task_retention_days"] == 3
    assert client.get("/v2/tasks/old").json()["status"] == "not_found"
    assert client.get("/v2/tasks/done").json()["result"] == {"full_text": "仅详情可读"}
    failed = client.get("/v2/tasks/unfinished").json()
    assert failed["status"] == "failed" and failed["error"] == "service restarted"
    assert client.delete("/v2/tasks/unfinished?intent=cancel").json()["status"] == "already_failed"
    assert client.delete("/v2/tasks/unfinished?intent=delete").json()["status"] == "deleted"


def test_history_policy_and_intents_require_original_auth(history, monkeypatch):
    client, _, store = history
    archive(store, "x")
    monkeypatch.setattr(cfg, "API_KEY", "test-key")
    for headers in ({}, {"Authorization": "Bearer invalid"}):
        assert client.get("/v2/policy", headers=headers).status_code == 401
        for prefix in ("/v1", "/v2"):
            assert client.get(prefix + "/tasks?history=true&paged=true", headers=headers).status_code == 401
            assert client.delete(prefix + "/tasks/x", headers=headers).status_code == 401
        for intent in ("cancel", "delete"):
            assert client.delete(f"/v2/tasks/x?intent={intent}", headers=headers).status_code == 401
    headers = {"Authorization": "Bearer test-key"}
    assert client.get("/v1/policy", headers=headers).status_code == 404
    assert client.get("/v2/policy", headers=headers).json() == {
        "task_persistence": True, "task_retention_days": 0,
        "task_result_ttl_seconds": cfg.TASK_RESULT_TTL,
        "task_cleanup_interval_seconds": cfg.TASK_CLEANUP_INTERVAL,
        "max_upload_bytes": routes.MAX_AUDIO_FILE_SIZE * 1024 * 1024,
        "speaker_auto_enroll": None, "stream_speaker_auto_enroll": None, "speaker_store_audio": None,
    }
    assert client.delete("/v2/tasks/x?intent=invalid", headers=headers).status_code == 422
    assert store.get_status("x") == "completed"


def test_v2_detail_retries_store_error_without_changing_legacy_misses(history):
    client, manager, store = history
    archived = archive(store, "archived")
    manager._tasks["memory"] = dict(archived, task_id="memory")
    store._conn.execute("ALTER TABLE tasks RENAME TO unavailable")
    assert store.get_task("archived") is None
    for path in ("/v1/tasks/archived", "/v1/asr/archived"):
        response = client.get(path)
        assert response.status_code == 200 and response.json()["status"] == "not_found"
    assert client.get("/v2/tasks/memory").json()["status"] == "completed"
    response = client.get("/v2/tasks/archived")
    assert response.status_code == 503 and "任务历史暂不可用" in response.json()["detail"]

    store._conn.execute("ALTER TABLE unavailable RENAME TO tasks")
    assert client.get("/v2/tasks/archived").json()["result"] == archived["result"]
    missing = client.get("/v2/tasks/missing")
    assert missing.status_code == 200 and missing.json()["status"] == "not_found"


def test_unavailable_history_is_not_an_empty_page_or_missing_task(history):
    client, _, store = history
    archive(store, "archived")
    store.close()
    responses = [
        client.get("/v2/tasks?history=true&paged=true"),
        client.delete("/v2/tasks/archived?intent=cancel"),
        client.delete("/v2/tasks/archived?intent=delete"),
    ]
    for response in responses:
        assert response.status_code == 503
        assert "任务历史暂不可用" in response.json()["detail"]
    # 老调用继续返回可用的内存摘要。
    for prefix in ("/v1", "/v2"):
        assert client.get(prefix + "/tasks?history=true").json() == {"total": 0, "tasks": []}
