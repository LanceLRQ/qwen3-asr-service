"""一体部署和独立宿主复用同一份网页路由与静态资源。"""
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.web.page import ASSET_PREFIX, TEMPLATES, WEB_DIR
from app.web.views import build_web_router

logger = logging.getLogger(__name__)
ASSETS_DIR = WEB_DIR / "assets"


def mount_web(app: FastAPI, repo_root: Path) -> bool:
    """仅检查入口资源是否存在，返回根路径能否跳转到文件页。"""
    for name in ("app.css", "common.js", "vendor/vue-3.5.35.global.prod.js", "vendor/naive-ui-2.44.1.prod.js"):
        if not (ASSETS_DIR / name).is_file():
            logger.warning("缺少 Web UI 静态资源 %s，未挂载网页", ASSETS_DIR / name)
            return False

    repo_root = repo_root.resolve()
    app.include_router(build_web_router(repo_root))
    # 仅当前版本前缀生效，旧页面的延迟加载不会回退到另一版脚本。
    app.mount(ASSET_PREFIX, StaticFiles(directory=ASSETS_DIR), name="versioned-web-assets")
    app.mount("/web-ui/assets", StaticFiles(directory=ASSETS_DIR), name="web-assets")
    media = repo_root / "docs" / "images"
    if media.is_dir() and media.resolve() == media:
        app.mount("/web-ui/docs-media", StaticFiles(directory=media), name="docs-media")

    # 文件页单独缺失时仍可直接访问实时、声纹和帮助页面。
    for path in (TEMPLATES["index"], ASSETS_DIR / "offline.js",
                 ASSETS_DIR / "tasks.js", ASSETS_DIR / "capabilities.js", ASSETS_DIR / "parameters.js"):
        if not path.is_file():
            logger.warning("缺少 Web UI 文件页资源 %s，根路径不跳转", path)
            return False
    return True
