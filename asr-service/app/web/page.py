"""仅在访问对应页面时读取模板，失败后允许重试。"""
from functools import cache
import logging
from pathlib import Path

from fastapi import HTTPException

from app.web.version import ASSET_VERSION, WEB_UI_VERSION

logger = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent
ASSET_PREFIX = f"/web-ui/assets/v/{ASSET_VERSION}"
TEMPLATES = {name: WEB_DIR / f"{name}.html" for name in ("index", "stream", "speakers", "docs_template")}


@cache
def load_page(name: str) -> str:
    try:
        html = TEMPLATES[name].read_text(encoding="utf-8")
        if name == "index":
            example = WEB_DIR / "assets" / "example"
            complete = all((example / item).is_file() for item in ("review.wav", "review.json", "README.md"))
            html = html.replace("__HAS_EXAMPLE__", "1" if complete else "0")
        return (
            html.replace("__WEB_UI_VERSION__", WEB_UI_VERSION)
            .replace("__ASSET_VERSION__", ASSET_VERSION)
            .replace("/web-ui/assets/", ASSET_PREFIX + "/")
        )
    except OSError as exc:
        logger.error("Web UI 模板读取失败: %s", exc)
        raise HTTPException(503, "页面模板缺失或不可读，请检查 Web UI 安装") from exc
