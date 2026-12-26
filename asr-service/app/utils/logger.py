import os
import logging
from app.config import LOG_FILE, LOG_DIR


def _hide_ws_query(record: logging.LogRecord) -> bool:
    """旧客户端通过查询参数鉴权，Uvicorn 在握手成功和拒绝时都会记录请求路径。"""
    if str(record.msg).startswith('%s - "WebSocket %s"'):
        client, url, *rest = record.args
        record.args = (client, url.partition("?")[0], *rest)
    return True


def setup_logger():
    """配置全局日志"""
    os.makedirs(LOG_DIR, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    root.handlers.clear()

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    root.addHandler(stream_handler)

    logging.getLogger("uvicorn.error").addFilter(_hide_ws_query)
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.setLevel(logging.WARNING)
    access_logger.propagate = False
