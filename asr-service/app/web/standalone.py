"""独立网页入口，在 asr-service 下运行 uvicorn app.web.standalone:create_app --factory。"""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import RedirectResponse

from app.web.mount import mount_web


def create_app() -> FastAPI:
    app = FastAPI(title="Qwen3-ASR Web UI", openapi_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    # 源码和镜像均把 README 和 docs 放在应用目录的上一级。
    web_ready = mount_web(app, Path(__file__).resolve().parents[3])

    @app.get("/")
    async def root():
        if not web_ready:
            raise HTTPException(503, "缺少网页资源，请检查 Web UI 安装")
        return RedirectResponse("/web-ui")

    return app
