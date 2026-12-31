"""网页路由。每个宿主独立持有文档目录和渲染缓存。"""
from functools import cache
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, Response

from app.web.page import load_page


def _page(content: str) -> HTMLResponse:
    # 浏览器每次导航获取同一发布版本的模块入口，动态 import 使用同一资源目录。
    return HTMLResponse(content, headers={"Cache-Control": "no-store"})


def build_web_router(repo_root: Path) -> APIRouter:
    router = APIRouter(prefix="/web-ui", default_response_class=HTMLResponse)

    @router.get("/tasks")
    @router.get("")
    def web_ui():
        return _page(load_page("index"))

    @router.get("/stream")
    def web_ui_stream():
        return _page(load_page("stream"))

    @router.get("/speakers")
    def web_ui_speakers():
        return _page(load_page("speakers"))

    @cache
    def docs_site():
        try:
            from app.web.docs_site import DocsSite
        except ModuleNotFoundError as exc:
            if exc.name != "markdown":
                raise
            raise HTTPException(503, "文档中心缺少 Markdown 依赖，请安装 markdown") from exc
        return DocsSite(repo_root)

    @router.get("/skill.zip", include_in_schema=False)
    def skill_zip():
        package = docs_site().skill_package()
        if not package:
            raise HTTPException(404, "未安装完整 Skill")
        return Response(package, media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="qwen3-asr-service.zip"',
            "Cache-Control": "no-store",
        })

    @router.get("/docs")
    def web_ui_docs_index():
        return web_ui_docs_page("readme")

    @router.get("/docs/{slug:path}")
    def web_ui_docs_page(slug: str):
        page = docs_site().render_doc_page(slug)
        if page is None:
            raise HTTPException(404, "文档不存在")
        return _page(page)

    return router
