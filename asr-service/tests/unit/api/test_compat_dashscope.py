"""app/api/compat/dashscope_routes.py 集成测试（TestClient + 假 TaskManager + mock fetch）。

DashScope 下载+入队走 BackgroundTasks，TestClient 会在响应后执行并等待其完成，故提交返回
即可轮询。覆盖：提交校验、全链路提交→轮询→二跳、多 file_urls、下载失败/队列满隔离、
GET/POST 轮询、external base url / X-Forwarded、缺 async header、超量、鉴权、未知 task。
"""
import asyncio
import queue

import pytest

import app.config as cfg
from app.api.compat.fetch import FetchError, fetch_to_local

SUBMIT_URL = "/compat/dashscope/api/v1/services/audio/asr/transcription"

RESULT = {
    "segments": [
        {"start": 0.0, "end": 3.2, "text": "你好", "speaker": "A",
         "words": [{"text": "你", "start": 0.0, "end": 0.2}]},
        {"start": 3.2, "end": 5.0, "text": "世界"},
    ],
    "full_text": "你好世界",
    "language": "zh",
}


class FakeTM:
    def __init__(self, *, status="completed", result=None, full=False):
        self.status = status
        self.result = RESULT if result is None else result
        self.full = full
        self.counter = 0
        self.submitted = []

    def submit(self, **kwargs):
        if self.full:
            raise queue.Full()
        tid = f"inner-{self.counter}"
        self.counter += 1
        self.submitted.append(kwargs)
        return tid

    def get_task(self, task_id):
        return {"status": self.status, "result": self.result}


async def _ok_fetch(url, **kwargs):
    return f"/fake/{url.rsplit('/', 1)[-1]}"


@pytest.fixture
def ds_client(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.compat import dashscope_routes
    from app.api.compat.errors import register_compat_exception_handlers

    def _make(task_manager=None, api_key="", fetch=_ok_fetch):
        monkeypatch.setattr(cfg, "API_KEY", api_key)
        monkeypatch.setattr(dashscope_routes, "fetch_to_local", fetch)
        dashscope_routes._registry.clear()
        dashscope_routes.init_dashscope_routes(task_manager=task_manager)
        app = FastAPI()
        register_compat_exception_handlers(app)
        app.include_router(dashscope_routes.build_dashscope_router())
        return TestClient(app)

    return _make


def _submit(client, urls, *, params=None, async_header=True, headers=None):
    body = {"model": "paraformer-v2", "input": {"file_urls": urls}}
    if params:
        body["parameters"] = params
    h = dict(headers or {})
    if async_header:
        h["X-DashScope-Async"] = "enable"
    return client.post(SUBMIT_URL, json=body, headers=h)


# ─── 提交校验 ───

def test_submit_missing_async_header_400(ds_client):
    client = ds_client(task_manager=FakeTM())
    r = _submit(client, ["http://x/a.wav"], async_header=False)
    assert r.status_code == 400
    body = r.json()
    assert body["code"] == "InvalidParameter" and "request_id" in body


def test_submit_empty_file_urls_400(ds_client):
    client = ds_client(task_manager=FakeTM())
    r = _submit(client, [])
    assert r.status_code == 400
    assert r.json()["code"] == "InvalidParameter"


def test_submit_too_many_file_urls_400(ds_client):
    client = ds_client(task_manager=FakeTM())
    r = _submit(client, [f"http://x/{i}.wav" for i in range(17)])
    assert r.status_code == 400
    assert r.json()["code"] == "InvalidParameter"


def test_submit_returns_pending_task_id(ds_client):
    tm = FakeTM()
    client = ds_client(task_manager=tm)
    r = _submit(client, ["http://x/a.wav"])
    assert r.status_code == 200
    out = r.json()["output"]
    assert out["task_status"] == "PENDING" and out["task_id"]
    # BackgroundTasks 已执行：fetch+submit 完成
    assert len(tm.submitted) == 1


# ─── 全链路 submit → poll → 二跳 ───

def test_poll_openapi_operation_ids(ds_client):
    # 逐个核对方法，避免 GET 和 POST 共用一个随进程变化的 operationId。
    paths = ds_client().get("/openapi.json").json()["paths"]
    poll = paths["/compat/dashscope/api/v1/tasks/{task_id}"]
    assert {method: op["operationId"] for method, op in poll.items()} == {
        "get": "query_task_compat_dashscope_api_v1_tasks__task_id__get",
        "post": "query_task_compat_dashscope_api_v1_tasks__task_id__post",
    }


@pytest.mark.parametrize("path, expected", [
    ("/dir/interview.wav", "interview.wav"), ("/dir/", "audio.wav"), ("", "audio.wav"),
])
def test_only_url_path_reaches_task_history(ds_client, tm_factory, tmp_path, path, expected):
    from app.runtime.task_store import TaskStore

    url = f"https://example.invalid{path}?signature=private/path#fragment"
    fetched = []

    async def fetch(source, **kwargs):
        fetched.append(source)
        return str(tmp_path / "local.wav")

    store = TaskStore(str(tmp_path / "tasks.db"))
    try:
        tm = tm_factory(start=True, processor=lambda task: RESULT, store=store)
        client = ds_client(task_manager=tm, fetch=fetch)
        tid = _submit(client, [url]).json()["output"]["task_id"]
        task, = tm.list_tasks()
        assert tm.wait_done(task["task_id"], timeout=3)["wav_name"] == expected
        assert store.get_task(task["task_id"])["wav_name"] == expected
        assert [row["wav_name"] for row in store.list_history()] == [expected]
        assert not store.list_history(filename="signature")
        result = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]["results"][0]
        assert fetched == [url] and result["file_url"] == url
    finally:
        store.close()


def test_full_flow_succeeded(ds_client):
    tm = FakeTM()
    client = ds_client(task_manager=tm)
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]

    poll = client.get(f"/compat/dashscope/api/v1/tasks/{tid}")
    out = poll.json()["output"]
    assert out["task_status"] == "SUCCEEDED"
    assert out["task_metrics"] == {"TOTAL": 1, "SUCCEEDED": 1, "FAILED": 0}
    url = out["results"][0]["transcription_url"]
    assert url and url.endswith(f"/tasks/{tid}/transcription/0")

    doc = client.get(f"/compat/dashscope/api/v1/tasks/{tid}/transcription/0").json()
    assert doc["transcripts"][0]["text"] == "你好世界"
    assert doc["transcripts"][0]["sentences"][0]["begin_time"] == 0
    assert doc["transcripts"][0]["sentences"][0]["end_time"] == 3200


def test_poll_via_post(ds_client):
    tm = FakeTM()
    client = ds_client(task_manager=tm)
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
    poll = client.post(f"/compat/dashscope/api/v1/tasks/{tid}")
    assert poll.status_code == 200
    assert poll.json()["output"]["task_status"] == "SUCCEEDED"


def test_poll_running_status(ds_client):
    tm = FakeTM(status="processing")
    client = ds_client(task_manager=tm)
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
    out = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]
    assert out["task_status"] == "RUNNING"
    assert out["results"][0]["transcription_url"] is None


def test_multi_file_urls(ds_client):
    tm = FakeTM()
    client = ds_client(task_manager=tm)
    tid = _submit(client, ["http://x/a.wav", "http://x/b.wav"]).json()["output"]["task_id"]
    assert len(tm.submitted) == 2
    out = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]
    assert out["task_metrics"]["TOTAL"] == 2 and out["task_status"] == "SUCCEEDED"
    assert len(out["results"]) == 2


# ─── 失败隔离 ───

def test_download_failure_isolated(ds_client):
    async def fail_fetch(url, **kwargs):
        raise FetchError("FetchForbidden", "blocked private")
    tm = FakeTM()
    client = ds_client(task_manager=tm, fetch=fail_fetch)
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
    out = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]
    assert out["task_status"] == "FAILED"
    sub = out["results"][0]
    assert sub["subtask_status"] == "FAILED" and sub["code"] == "FetchForbidden"
    assert tm.submitted == []   # 下载失败不入队


def test_partial_failure(ds_client):
    async def selective_fetch(url, **kwargs):
        if url.endswith("bad.wav"):
            raise FetchError("FetchTooLarge", "too big")
        return f"/fake/{url.rsplit('/', 1)[-1]}"
    tm = FakeTM()
    client = ds_client(task_manager=tm, fetch=selective_fetch)
    tid = _submit(client, ["http://x/good.wav", "http://x/bad.wav"]).json()["output"]["task_id"]
    out = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]
    # 一成一败 → 聚合 SUCCEEDED（有成功且无进行中）
    assert out["task_status"] == "SUCCEEDED"
    assert out["task_metrics"] == {"TOTAL": 2, "SUCCEEDED": 1, "FAILED": 1}


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_incomplete_transcription_fails_without_download_url(ds_client, method):
    result = {**RESULT, "full_text": "你好", "warnings": ["with_words", "asr"]}
    client = ds_client(task_manager=FakeTM(result=result))
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
    path = f"/compat/dashscope/api/v1/tasks/{tid}"
    out = client.request(method, path).json()["output"]
    assert out["task_status"] == "FAILED"
    assert out["task_metrics"] == {"TOTAL": 1, "SUCCEEDED": 0, "FAILED": 1}
    sub = out["results"][0]
    assert sub["subtask_status"] == "FAILED" and sub["code"] == "InternalError"
    assert sub["message"] and sub["transcription_url"] is None


def test_incomplete_transcription_cannot_be_fetched_directly(ds_client):
    client = ds_client(task_manager=FakeTM(result={**RESULT, "warnings": ["asr"]}))
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
    r = client.get(f"/compat/dashscope/api/v1/tasks/{tid}/transcription/0")
    assert r.status_code == 500 and r.json()["code"] == "InternalError"
    assert "transcripts" not in r.json() and "你好" not in r.text


def test_incomplete_file_does_not_block_auxiliary_degradation(ds_client, tm_factory, make_wav):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.engines.asr_result import ASRResult, BackendCapabilities
    from app.pipeline.asr_pipeline import ASRPipeline

    async def fetch(url, **kwargs):
        return make_wav(3, name=url.rsplit("/", 1)[-1])

    def process(task):
        # 让真实流水线生成缺段和辅助降级两类警告，下载顺序不影响故障注入。
        second = RuntimeError("private-error") if task["wav_name"] == "bad.wav" else ASRResult("世界。")
        engine = SimpleNamespace(capabilities=BackendCapabilities(),
                                 transcribe=Mock(side_effect=[ASRResult("你好。"), second]))
        vad = SimpleNamespace(detect=lambda _: [(0, 1000), (2000, 3000)])
        return ASRPipeline(engine, vad).run(task["file_path"], options={"max_segment": 1, "diarize": True})

    tm = tm_factory(start=True, processor=process)
    client = ds_client(task_manager=tm, fetch=fetch)
    tid = _submit(client, ["http://x/bad.wav", "http://x/good.wav"]).json()["output"]["task_id"]
    for task in tm.list_tasks():
        done = tm.wait_done(task["task_id"], timeout=5)
        assert done["status"] == "completed"
        warnings = done["result"]["warnings"]
        assert "diarize" in warnings
        assert ("asr" in warnings) == (task["wav_name"] == "bad.wav")
    out = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]
    assert out["task_status"] == "SUCCEEDED"
    assert out["task_metrics"] == {"TOTAL": 2, "SUCCEEDED": 1, "FAILED": 1}
    bad, good = out["results"]
    assert bad["code"] == "InternalError" and bad["transcription_url"] is None
    assert "private-error" not in bad["message"]
    assert client.get(good["transcription_url"]).json()["transcripts"][0]["text"] == "你好。世界。"


@pytest.mark.parametrize("failure,code", [
    ("url", "FetchForbidden"), ("download", "InternalError"),
    ("submit", "InternalError"), ("full", "Throttling"),
])
def test_background_failure_is_terminal_and_isolated(ds_client, tmp_path, failure, code):
    class SelectiveTM(FakeTM):
        def submit(self, **kwargs):
            if kwargs["wav_name"] == "bad.wav":
                if failure == "full":
                    raise queue.Full()
                raise RuntimeError("private-error")
            return super().submit(**kwargs)

    async def fetch(url, **kwargs):
        if url.endswith("bad.wav"):
            if failure == "url":
                return await fetch_to_local(url, **kwargs)
            if failure == "download":
                raise OSError("private-error")
        else:
            await asyncio.sleep(0)  # 同批另一项仍在下载时发生异常
        path = tmp_path / url.rsplit("/", 1)[-1]
        path.write_bytes(b"audio")
        return str(path)

    tm = SelectiveTM()
    client = ds_client(task_manager=tm, fetch=fetch)
    bad_url = "https://[invalid/bad.wav" if failure == "url" else "http://x/bad.wav"
    tid = _submit(client, [bad_url, "http://x/good.wav"]).json()["output"]["task_id"]
    for method in ("GET", "POST"):
        out = client.request(method, f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]
        assert out["task_status"] == "SUCCEEDED"
        assert out["task_metrics"] == {"TOTAL": 2, "SUCCEEDED": 1, "FAILED": 1}
        bad, good = out["results"]
        assert bad["subtask_status"] == "FAILED" and bad["code"] == code
        assert "private-error" not in bad["message"] and bad["transcription_url"] is None
        assert client.get(good["transcription_url"]).json()["transcripts"][0]["text"] == "你好世界"
    assert [item["wav_name"] for item in tm.submitted] == ["good.wav"]
    assert list(tmp_path.iterdir()) == [tmp_path / "good.wav"]


def test_queue_full_throttling(ds_client):
    tm = FakeTM(full=True)
    client = ds_client(task_manager=tm)
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
    out = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]
    sub = out["results"][0]
    assert sub["subtask_status"] == "FAILED" and sub["code"] == "Throttling"


# ─── 参数映射 ───

def test_diarization_and_speaker_count_handling(ds_client):
    tm = FakeTM()
    client = ds_client(task_manager=tm)
    _submit(client, ["http://x/a.wav"],
            params={"language_hints": ["en"], "diarization_enabled": True, "speaker_count": 3})
    opts = tm.submitted[0]["options"]
    assert opts == {"diarize": True}          # speaker_count 被忽略，不进 options
    assert tm.submitted[0]["language"] == "English"   # ISO 码 en 归一为 Qwen 规范名


# ─── external base url / forwarded ───

def test_external_base_url(ds_client, monkeypatch):
    monkeypatch.setattr(cfg, "COMPAT_EXTERNAL_BASE_URL", "https://ext.example.com")
    tm = FakeTM()
    client = ds_client(task_manager=tm)
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
    url = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]["results"][0]["transcription_url"]
    assert url.startswith("https://ext.example.com/compat/dashscope/api/v1/tasks/")


def test_x_forwarded_host(ds_client, monkeypatch):
    monkeypatch.setattr(cfg, "COMPAT_EXTERNAL_BASE_URL", None)
    tm = FakeTM()
    client = ds_client(task_manager=tm)
    tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
    url = client.get(f"/compat/dashscope/api/v1/tasks/{tid}",
                     headers={"X-Forwarded-Proto": "https",
                              "X-Forwarded-Host": "real.example.com"}
                     ).json()["output"]["results"][0]["transcription_url"]
    assert url.startswith("https://real.example.com/")


# ─── 未知任务 / 鉴权 ───

@pytest.mark.parametrize("mixed", [False, True])
def test_expired_result_never_returns_to_pending(ds_client, tm_factory, tmp_path, mixed):
    async def fetch(url, **kwargs):
        return str(tmp_path / url.rsplit("/", 1)[-1])

    tm = tm_factory(start=True, processor=lambda task: RESULT)
    client = ds_client(task_manager=tm, fetch=fetch)
    urls = ["http://x/old.wav"] + (["http://x/new.wav"] if mixed else [])
    tid = _submit(client, urls).json()["output"]["task_id"]
    path = f"/compat/dashscope/api/v1/tasks/{tid}"
    tasks = {t["wav_name"]: tm.wait_done(t["task_id"], timeout=3) for t in tm.list_tasks()}
    old_url = client.get(path).json()["output"]["results"][0]["transcription_url"]
    assert client.get(old_url).status_code == 200

    # 父记录仍在活跃轮询，只有第一个文件超过结果保留期。
    tasks["old.wav"]["finished_at"] = "2000-01-01T00:00:00"
    tm._cleanup_expired_tasks()
    for poll in (client.get, client.post):
        out = poll(path).json()["output"]
        assert out["task_status"] == ("SUCCEEDED" if mixed else "FAILED")
        assert out["task_metrics"] == {"TOTAL": len(urls), "SUCCEEDED": int(mixed), "FAILED": 1}
        sub = out["results"][0]
        assert sub["subtask_status"] == "FAILED" and sub["code"] == "UNKNOWN_TASK"
        assert sub["transcription_url"] is None
        if mixed:
            assert client.get(out["results"][1]["transcription_url"]).status_code == 200
    r = client.get(old_url)
    assert r.status_code == 404 and r.json()["code"] == "UNKNOWN_TASK"


def test_waiting_for_download_or_processing_stays_pending(ds_client, monkeypatch):
    from app.api.compat import dashscope_routes

    async def downloading(rec):
        pass

    client = ds_client(task_manager=FakeTM(status="pending"))
    for waiting_for_download in (False, True):
        if waiting_for_download:
            monkeypatch.setattr(dashscope_routes, "_process_parent", downloading)
        tid = _submit(client, ["http://x/a.wav"]).json()["output"]["task_id"]
        out = client.get(f"/compat/dashscope/api/v1/tasks/{tid}").json()["output"]
        assert out["task_status"] == out["results"][0]["subtask_status"] == "PENDING"
        assert out["results"][0]["code"] is None


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_poll_auth_and_unknown_task(ds_client, method):
    client = ds_client(task_manager=FakeTM(), api_key="sk-secret")
    path = "/compat/dashscope/api/v1/tasks/nope"
    r = client.request(method, path)
    assert r.status_code == 401 and r.json()["code"] == "InvalidApiKey"
    r = client.request(method, path, headers={"Authorization": "Bearer sk-secret"})
    assert r.status_code == 404 and r.json()["code"] == "UNKNOWN_TASK"


def test_transcription_unknown_task_404(ds_client):
    client = ds_client(task_manager=FakeTM())
    r = client.get("/compat/dashscope/api/v1/tasks/nope/transcription/0")
    assert r.status_code == 404 and r.json()["code"] == "UNKNOWN_TASK"


def test_auth_missing_token_401(ds_client):
    client = ds_client(task_manager=FakeTM(), api_key="sk-secret")
    r = _submit(client, ["http://x/a.wav"])
    assert r.status_code == 401 and r.json()["code"] == "InvalidApiKey"


def test_auth_valid_token_ok(ds_client):
    client = ds_client(task_manager=FakeTM(), api_key="sk-secret")
    r = _submit(client, ["http://x/a.wav"], headers={"Authorization": "Bearer sk-secret"})
    assert r.status_code == 200
