"""用全新解释器验证实际文件布局、首次导入和读取次数，避开 pytest 模块缓存。"""
from pathlib import Path
import shutil
import subprocess
import sys
from textwrap import dedent

import pytest
from fastapi.testclient import TestClient

from .test_main_serve_mode import _args, _mock_standard_engines, isolated_create_app

APP = Path(__file__).resolve().parents[3] / "app"


def test_proxy_suppresses_request_lines_only_on_native_websocket():
    config = (APP.parents[1] / "docker/web-ui.nginx.conf.example").read_text(encoding="utf-8")
    before, locations = config.split("location = /v2/asr/stream {")
    websocket, after = locations.split("}", 1)
    for directive in ("access_log off;", "error_log /dev/null;"):
        assert directive in websocket and directive not in before + after
    for directive in ("proxy_pass http://qwen_asr;", "proxy_http_version 1.1;",
                      "proxy_set_header Authorization $http_authorization;",
                      "proxy_set_header Upgrade $http_upgrade;", "proxy_set_header Connection $qwen_connection;"):
        assert directive in websocket
    assert "location ^~ /v2/ {" in after and "proxy_pass http://qwen_asr;" in after


def _probe(cwd, code):
    script = """\
import os, sys
from pathlib import Path
sys.path.insert(0, os.getcwd())
imports, reads, scans = [], [], []

def record(event, args):
    if event == "import":
        imports.append(args[0])
    elif event == "open" and isinstance(args[0], str) and args[0].endswith((".html", ".md")):
        reads.append(Path(args[0]).name)
    elif event in ("os.listdir", "os.scandir") and isinstance(args[0], str):
        if "docs" in Path(args[0]).parts:
            scans.append(args[0])
    elif event == "sqlite3.connect":
        raise AssertionError("不应创建数据库")

sys.addaudithook(record)
"""
    subprocess.run([sys.executable, "-I", "-c", script + dedent(code)], cwd=cwd, check=True)


def test_standalone_imports_and_template_reads(tmp_path):
    # 只复制网页包。仓库中的 app.config、模型、业务路由和数据库均不在搜索路径上。
    host = tmp_path / "host"
    shutil.copytree(APP / "web", host / "app/web", ignore=shutil.ignore_patterns("__pycache__"))
    (host / "app/__init__.py").touch()
    (tmp_path / "README.md").write_text("# Home", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/deployment.md").write_text("# Deployment", encoding="utf-8")
    _probe(host, """
        from fastapi.testclient import TestClient
        import app.web.views
        from app.web.standalone import create_app

        client = TestClient(create_app())
        assert not reads and not scans, (reads, scans)
        assert client.get("/web-ui").status_code == 200
        assert client.get("/web-ui").status_code == 200
        assert reads == ["index.html"] and not scans, (reads, scans)
        assert "app.web.docs_site" not in sys.modules and "markdown" not in sys.modules

        stream = Path("app/web/stream.html")
        backup = stream.rename("stream.html")
        assert client.get("/web-ui/stream").status_code == 503
        assert client.get("/web-ui/speakers").status_code == 200
        backup.rename(stream)
        assert client.get("/web-ui/stream").status_code == 200
        assert client.get("/web-ui/assets/common.js").status_code == 200
        assert "markdown" not in imports and "app.web.docs_site" not in imports

        sys.modules["markdown"] = None
        missing = client.get("/web-ui/docs")
        assert missing.status_code == 503 and "Markdown" in missing.text
        assert client.get("/web-ui").status_code == 200
        del sys.modules["markdown"]
        assert client.get("/web-ui/docs").status_code == 200
        assert client.get("/web-ui/docs").status_code == 200
        assert "markdown" in sys.modules and "app.web.docs_site" in sys.modules
        assert reads.count("docs_template.html") == reads.count("README.md") == 1, reads
        assert "deployment.md" not in reads
        assert client.get("/web-ui/docs/deployment").status_code == 200
        assert reads.count("deployment.md") == 1
        blocked = {"app.main", "app.config", "app.engines", "app.runtime", "app.api",
                   "app.pipeline", "app.offline", "torch", "openvino", "vllm"}
        assert not blocked.intersection(imports), blocked.intersection(imports)
    """)


def test_api_and_python_without_web_package_or_markdown(tmp_path):
    shutil.copytree(APP, tmp_path / "app", ignore=shutil.ignore_patterns("web", "__pycache__"))
    shutil.copytree(APP / "web", tmp_path / "optional-web", ignore=shutil.ignore_patterns("__pycache__"))
    _probe(tmp_path, """
        from importlib import invalidate_caches
        from unittest.mock import Mock, patch
        sys.modules["markdown"] = None
        from app.offline import open_offline, OfflineASR
        from app.runtime.assembly import Models

        offline = OfflineASR(lambda path, **kwargs: {"full_text": "ok"}, {})
        with patch("app.runtime.assembly.load_offline", return_value=(offline, None)):
            with open_offline(["--no-config", "--web"]) as service:
                assert service.transcribe("fixture.wav")["full_text"] == "ok"
        assert "fastapi" not in sys.modules and "app.runtime.task_manager" not in sys.modules

        from fastapi.testclient import TestClient
        import app.main as main
        main.setup_logger = lambda: None
        service = Mock(capabilities=dict(mode="standard", offline_api=True, word_timestamps=False,
                       speaker_labels=False, speaker_identification=False, audio_tagging=False))
        models = Models("cpu", "0.6b", "openvino", None, vad=Mock(BACKEND="mock"))
        main.load_offline = Mock(return_value=(service, models))
        for flag in ("--no-web", "--web"):
            client = TestClient(main.create_app(main.parse_args(["--no-config", flag])))
            assert client.get("/", follow_redirects=False).status_code == 200
            assert client.get("/v2/health").status_code == 200
            assert client.get("/v2/capabilities").status_code == 200
            assert client.get("/web-ui").status_code == 404
            if flag == "--no-web":
                assert "app.web" not in imports and "app.web.mount" not in imports
        assert not reads and not scans, (reads, scans)

        # 补上网页包，但仍缺少 Markdown 和实时页，文件页与原 API 应可继续使用。
        Path("optional-web").rename("app/web")
        Path("app/web/stream.html").unlink()
        invalidate_caches()
        client = TestClient(main.create_app(main.parse_args(["--no-config", "--web"])))
        assert not reads and not scans, (reads, scans)
        assert client.get("/web-ui").status_code == 200
        assert client.get("/web-ui/stream").status_code == 503
        assert client.get("/web-ui/docs").status_code == 503
        assert client.get("/v2/health").status_code == 200
        assert client.get("/web-ui").status_code == 200
    """)


@pytest.mark.parametrize("missing", ["assets", "index", "tasks.js", "capabilities.js", "parameters.js"])
def test_missing_web_resources_keep_api(missing, isolated_create_app, monkeypatch, tmp_path, caplog):
    import app.main as main
    from app.web import mount

    _mock_standard_engines(monkeypatch)
    monkeypatch.setattr(main, "setup_logger", lambda: None)
    if missing == "assets":
        monkeypatch.setattr(mount, "ASSETS_DIR", tmp_path)
    elif missing == "index":
        monkeypatch.setitem(mount.TEMPLATES, "index", tmp_path / "index.html")
    else:
        is_file = Path.is_file
        monkeypatch.setattr(Path, "is_file", lambda path: path != mount.ASSETS_DIR / missing and is_file(path))
    with TestClient(main.create_app(_args(web=True, device="auto"))) as client:
        root = client.get("/", follow_redirects=False)
        assert root.status_code == 200 and "检查安装" in root.json()["web_ui"]
        assert "缺少 Web UI" in caplog.text
        assert client.get("/v2/health").status_code == 200
        if missing == "assets":
            assert client.get("/web-ui").status_code == 404
        else:
            assert client.get("/web-ui/stream").status_code == 200
