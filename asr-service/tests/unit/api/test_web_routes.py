"""三种后端的 Web 开关、根路径和独立网页入口。"""
from collections import Counter
from contextlib import ExitStack
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.web.page import ASSET_PREFIX
from app.web.standalone import create_app
from app.web.version import ASSET_VERSION, WEB_UI_VERSION
from .test_main_serve_mode import _args, _mock_standard_engines, _mock_vllm_engine, isolated_create_app

PAGES = {
    "/web-ui": "offline.js",
    "/web-ui/tasks": "offline.js",
    "/web-ui/stream": "stream.js",
    "/web-ui/speakers": "speakers.js",
    "/web-ui/docs": "docs.js",
}


@pytest.mark.parametrize(("path", "entry"), PAGES.items())
def test_standalone_pages(path, entry):
    client = TestClient(create_app())
    response = client.get(path)
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert response.headers["cache-control"] == "no-store"
    html = response.text
    assert f'data-web-version="{WEB_UI_VERSION}"' in html
    assert f'data-asset-version="{ASSET_VERSION}"' in html
    assert 'id="web-boot"' in html
    assert "<!DOCTYPE html>" in html and 'id="app"' in html
    for asset in ("app.css", "vendor/vue-3.5.35.global.prod.js", "vendor/naive-ui-2.44.1.prod.js"):
        assert f"{ASSET_PREFIX}/{asset}" in html
    for script in ("offline.js", "stream.js", "speakers.js", "docs.js", "pcm-worklet.js"):
        assert (f'{ASSET_PREFIX}/{script}"' in html) == (script == entry)


def test_standalone_root_and_no_private_api():
    client = TestClient(create_app())
    root = client.get("/", follow_redirects=False)
    assert root.status_code == 307 and root.headers["location"] == "/web-ui"
    for path in ("/web-ui/unknown", "/v2/health", "/v2/asr", "/docs", "/openapi.json"):
        assert client.get(path).status_code == 404


@pytest.mark.parametrize("mode", ["standard", "remote", "vllm"])
def test_web_toggle_is_per_app(mode, isolated_create_app, monkeypatch):
    import app.main as main

    if mode == "vllm":
        _mock_vllm_engine(monkeypatch)
    else:
        _mock_standard_engines(monkeypatch)
    if mode == "remote":
        monkeypatch.setattr("app.engines.remote_asr_engine.RemoteASREngine.load", lambda self: None)
    load = Mock(wraps=main.load_offline)
    monkeypatch.setattr(main, "load_offline", load)

    # 先全部构造，再读根路径，避免仅测到全局变量最后一次赋值。
    apps = [main.create_app(_args(
        serve_mode=mode, device="auto", web=web, remote_base_url="https://example.invalid/v1",
        remote_model="fixture", remote_api_key="", remote_timeout=5,
    )) for web in (True, False, True)]
    assert load.call_count == 3

    routes = [Counter(route.path for route in app.routes) for app in apps]
    assert routes[0] == routes[2]
    assert routes[0] - routes[1] == Counter([
        *PAGES, "/web-ui/skill.zip", "/web-ui/docs/{slug:path}", ASSET_PREFIX, "/web-ui/assets", "/web-ui/docs-media",
    ])
    assert not routes[1] - routes[0]
    with ExitStack() as stack:
        on, off, again = [stack.enter_context(TestClient(app)) for app in apps]
        for client in (on, off, again):
            assert client.get("/docs").status_code == 200
            assert client.get("/v2/health").json()["mode"] == mode
            assert client.get("/v2/capabilities").json()["offline_api"] is True
        for client in (on, again):
            root = client.get("/", follow_redirects=False)
            assert root.status_code == 307 and root.headers["location"] == "/web-ui"
        root = off.get("/", follow_redirects=False)
        assert root.status_code == 200
        body = root.json()
        assert body["service"] == "Qwen3-ASR Service" and body["mode"] == mode
        assert body["health"] == "/v2/health" and body["capabilities"] == "/v2/capabilities"
        assert "--web" in body["web_ui"]
        for path in (*PAGES, "/web-ui/skill.zip", f"{ASSET_PREFIX}/common.js", "/web-ui/assets/common.js", "/web-ui/docs-media/offline.webp"):
            assert on.get(path).status_code == 200
            assert off.get(path).status_code == 404


def test_cli_can_disable_web_from_config(tmp_path, monkeypatch):
    from app.main import parse_args

    monkeypatch.setattr("app.config.CONFIG_FILE", None)
    config = tmp_path / "config.yaml"
    config.write_text("web: true\n", encoding="utf-8")
    assert parse_args(["--config", str(config)]).web is True
    assert parse_args(["--config", str(config), "--no-web"]).web is False
