"""核对 v2.4.2 发布契约、当前同步入口、实时握手及 v1 与 v2 共有路由。"""
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api import routes, common_routes
from .test_main_serve_mode import _args, _mock_standard_engines, _mock_vllm_engine, isolated_create_app


def _route_set(router):
    pairs = set()
    for r in router.routes:
        for m in getattr(r, "methods", set()) or set():
            if m in ("HEAD", "OPTIONS"):
                continue
            pairs.add((m, r.path))
    return pairs


# ─── 路由清单快照 ───

def test_v1_offline_route_inventory():
    got = _route_set(routes.build_offline_router("/v1", include_deprecated=True))
    assert got == {
        ("POST", "/v1/asr"),
        ("POST", "/v1/audio/tag"),
        ("GET", "/v1/tasks"),
        ("GET", "/v1/tasks/{task_id}"),
        ("DELETE", "/v1/tasks/{task_id}"),
        ("GET", "/v1/asr/{task_id}"),       # deprecated 别名
    }


def test_v2_offline_route_inventory_excludes_deprecated():
    got = _route_set(routes.build_offline_router("/v2"))
    assert got == {
        ("POST", "/v2/asr"),
        ("POST", "/v2/asr/sync"),
        ("POST", "/v2/audio/tag"),
        ("GET", "/v2/policy"),
        ("GET", "/v2/tasks"),
        ("GET", "/v2/tasks/{task_id}"),
        ("DELETE", "/v2/tasks/{task_id}"),
    }
    assert ("GET", "/v2/asr/{task_id}") not in got


def test_common_route_inventory():
    for prefix in ("/v1", "/v2"):
        got = _route_set(common_routes.build_common_router(prefix))
        assert got == {("GET", f"{prefix}/health"), ("GET", f"{prefix}/capabilities")}


def _wire_shape(schema):
    """忽略展示文案，统一两种 OpenAPI 二进制文件标记。"""
    shape = {k: v for k, v in schema.items() if k not in ("title", "description")}
    if shape.get("format") == "binary":
        del shape["format"]
        shape["contentMediaType"] = "application/octet-stream"
    if "items" in shape:
        shape["items"] = _wire_shape(shape["items"])
    return shape


def _check_v2_contract(spec):
    # 从 v2.4.2 的 OpenAPI 提取，允许新增入口和可选字段。升级实现时不要用新输出覆盖旧契约。
    baseline = json.loads(Path(__file__).with_name("v2.4.2.json").read_text(encoding="utf-8"))
    schemas = spec["components"]["schemas"]
    for key, old in baseline["operations"].items():
        method, path = key.split()
        op = spec["paths"][path][method.lower()]
        assert op["operationId"] == old["operationId"], key
        public = path in ("/v2/health", "/v2/capabilities")
        assert op.get("security", []) == ([] if public else [{"HTTPBearer": []}]), key
        params = {p["in"] + "." + p["name"]: p for p in op.get("parameters", [])}
        for name, shape in old.get("parameters", {}).items():
            assert _wire_shape(params[name]["schema"]) == shape, (key, name)
        assert {k for k, p in params.items() if p["required"]} == {
            k for k in old.get("parameters", {}) if k.startswith("path.")}, key
        if "body" in old:
            mime = "application/json" if method == "PATCH" else "multipart/form-data"
            assert op["requestBody"]["required"], key
            body = op["requestBody"]["content"][mime]["schema"]
            assert body["$ref"] == "#/components/schemas/" + old["body"], key
        else:
            assert not op.get("requestBody", {}).get("required"), key
        response = op["responses"][old["status"]]["content"]["application/json"]["schema"]
        assert response.get("$ref", response.get("type", "")).split("/")[-1] == old["response"], key

    for name, old in baseline["schemas"].items():
        current = schemas[name]
        assert sorted(current.get("required", [])) == old["required"], name
        for field, shape in old["properties"].items():
            assert _wire_shape(current["properties"][field]) == shape, (name, field)

    # 同步直调沿用任务表单，成功响应直接返回结果对象。
    sync = spec["paths"]["/v2/asr/sync"]["post"]
    assert sync["operationId"] == "sync_asr_v2_asr_sync_post"
    assert sync["security"] == spec["paths"]["/v2/asr"]["post"]["security"]
    assert sync["responses"]["200"]["content"]["application/json"]["schema"]["type"] == "object"
    form = sync["requestBody"]["content"]["multipart/form-data"]["schema"]
    sync_form = schemas[form["$ref"].split("/")[-1]]
    task_form = schemas["Body_submit_asr_v2_asr_post"]
    for key in ("properties", "required"):
        assert sync_form[key] == task_form[key]


@pytest.mark.parametrize("mode", ["standard", "vllm"])
def test_v2_published_contract(mode, isolated_create_app, monkeypatch):
    from app.main import create_app

    (_mock_vllm_engine if mode == "vllm" else _mock_standard_engines)(monkeypatch)
    with TestClient(create_app(_args(serve_mode=mode, device="auto", enable_stream=True))) as client:
        _check_v2_contract(client.get("/openapi.json").json())
        with client.websocket_connect("/v2/asr/stream") as ws:
            hello = ws.receive_json()
            assert (hello["type"], hello["protocol"], hello["protocol_version"]) == (
                "session.created", "qwen3-asr-stream", "1.0")
            assert hello["sample_rate"] == 16000
            assert {"partial_results", "word_timestamps", "languages_auto"} <= hello["capabilities"].keys()


# ─── v1 / v2 响应一致 ───

def test_v1_v2_list_tasks_identical(make_client):
    tm = MagicMock()
    tm.list_tasks.return_value = [
        {"task_id": "t1", "status": "completed", "progress": 1.0, "language": "zh",
         "created_at": "2026-06-03T10:00:00", "finished_at": None, "error": None},
    ]
    client = make_client(task_manager=tm)
    assert client.get("/v1/tasks").json() == client.get("/v2/tasks").json()


def test_v1_v2_task_detail_identical(make_client):
    tm = MagicMock()
    tm.get_task.return_value = {"task_id": "t1", "status": "processing", "progress": 0.4,
                                "result": None, "error": None}
    client = make_client(task_manager=tm)
    assert client.get("/v1/tasks/t1").json() == client.get("/v2/tasks/t1").json()


def test_v1_v2_cancel_identical(make_client):
    tm = MagicMock()
    tm.cancel_task.return_value = "pending"
    client = make_client(task_manager=tm)
    assert client.delete("/v1/tasks/t1").json() == client.delete("/v2/tasks/t1").json()


# ─── health 向后兼容（旧 8 字段不变 + 新增 mode/capabilities）───

def test_health_backward_compatible_fields(make_client):
    legacy = {
        "status": "ready", "device": "cpu", "model_size": "0.6b",
        "align_enabled": False, "punc_enabled": True,
        "asr_backend": "qwen_asr", "vad_backend": "pytorch", "punc_backend": "pytorch",
    }
    client = make_client(service_info=dict(legacy))
    body = client.get("/v1/health").json()
    for k, v in legacy.items():
        assert body[k] == v          # 旧字段值不变
    assert body["mode"] == "standard"   # 新增字段默认值
    assert body["capabilities"] is None
