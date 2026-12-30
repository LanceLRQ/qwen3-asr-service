"""通过真实挂载入口检查静态文件、压缩与 Worklet 注册名。"""
import re

import pytest
from fastapi.testclient import TestClient

from app.web.page import ASSET_PREFIX
from app.web.standalone import create_app

VENDOR_FILES = ["vue-3.5.35.global.prod.js", "naive-ui-2.44.1.prod.js"]
PAGE_SCRIPTS = ["common.js", "offline.js", "stream.js", "speakers.js", "docs.js", "pcm-worklet.js",
                "transcript.js", "diagnostics.js", "examples.js", "bundle.js", "parameters.js"]


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app()) as client:
        yield client


@pytest.mark.parametrize("name", VENDOR_FILES)
def test_vendor_served(client, name):
    resp = client.get(f"/web-ui/assets/vendor/{name}")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]
    assert len(resp.content) > 100_000, f"vendored 文件疑似损坏（过小）: {name}"


@pytest.mark.parametrize("name", PAGE_SCRIPTS)
def test_page_scripts_served(client, name):
    resp = client.get(f"/web-ui/assets/{name}")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]
    assert resp.content


def test_app_css_served(client):
    resp = client.get("/web-ui/assets/app.css")
    assert resp.status_code == 200
    assert "text/css" in resp.headers["content-type"]


def test_gzip_applied_to_large_asset(client):
    resp = client.get(
        "/web-ui/assets/vendor/naive-ui-2.44.1.prod.js",
        headers={"accept-encoding": "gzip"},
    )
    assert resp.status_code == 200
    assert resp.headers.get("content-encoding") == "gzip"


def test_unknown_asset_404(client):
    assert client.get("/web-ui/assets/vendor/nope.js").status_code == 404


def test_worklet_contains_processor_registration(client):
    script = client.get("/web-ui/assets/pcm-worklet.js")
    assert script.status_code == 200
    assert re.search(r"""registerProcessor\s*\(\s*['"]pcm-worklet['"]\s*,""", script.text)


@pytest.mark.parametrize("name", [*PAGE_SCRIPTS, "app.css", "snippets/http.py.txt",
                                  "snippets/stream.py.txt", "snippets/curl.sh.txt", "example/review.json"])
def test_versioned_asset_and_legacy_alias(client, name):
    versioned = client.get(f"{ASSET_PREFIX}/{name}")
    assert versioned.status_code == 200
    assert versioned.content == client.get(f"/web-ui/assets/{name}").content
    assert client.get(f"/web-ui/assets/v/obsolete/{name}").status_code == 404
