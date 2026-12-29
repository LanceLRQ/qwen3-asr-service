"""项目内离线转写入口。直接执行不创建 Web 服务、任务线程或任务库。"""
import logging
import os
import threading
from contextlib import ExitStack

from app import config as cfg
from app.runtime.offline import OfflineRunner
from app.utils.validation import normalize_request

logger = logging.getLogger(__name__)


class OfflineASR:
    def __init__(self, run, capabilities, *, args=None, resources=None):
        self.runner = OfflineRunner(run)
        self.capabilities = capabilities
        self._args = args
        self.resources = resources or ExitStack()
        self._tasks = None
        self.task_store = None
        self._lock = threading.Lock()
        self._closed = False

    def transcribe(self, audio_path, *, progress_callback=None, cancelled=None, **fields):
        """直接返回与原生任务 result 相同的业务结果。"""
        return self.runner.direct(
            os.fspath(audio_path), progress_callback=progress_callback, cancelled=cancelled,
            **normalize_request(**fields))

    def submit(self, audio_path, **fields):
        """异步提交。源文件由调用方保留至处理结束。"""
        path = os.fspath(audio_path)
        request = normalize_request(**fields)
        return self.tasks.submit(path, **request)

    @property
    def tasks(self):
        """首次提交或显式访问时才启动任务系统。"""
        from app.runtime.task_manager import TaskManager, offline_processor

        with self._lock:
            if self._closed:
                raise RuntimeError("离线服务已关闭")
            if self._tasks is None:
                if getattr(self._args, "enable_task_store", False):
                    self.task_store = _open_task_store(self._args)
                manager = TaskManager(max_queue_size=cfg.MAX_QUEUE_SIZE, store=self.task_store)
                manager.set_processor(offline_processor(manager, self.runner.queued))
                manager.start()
                self._tasks = manager
            return self._tasks

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._tasks is not None:
            self._tasks.shutdown(timeout=None)
        self.runner.close()
        try:
            self.resources.close()
        finally:
            if self.task_store is not None:
                self.task_store.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _open_task_store(args):
    from app.runtime.task_store import TaskStore

    db_path = os.path.join(cfg.BASE_DIR, args.task_db_path)
    try:
        store = TaskStore(db_path, retention_days=args.task_retention_days)
        dangling = store.close_dangling()
        if dangling:
            logger.warning("上次退出时有 %s 个未完成任务，已标记为失败", dangling)
        expired = store.cleanup_expired()
        if expired:
            logger.info("已清理 %s 个过期历史任务", expired)
        return store
    except Exception as e:
        logger.error("任务持久化初始化失败，本次以纯内存模式运行: %s", e)
        return None


def open_offline(argv=None):
    """按服务参数装配离线引擎。省略参数时读取默认项目配置，不解析宿主程序的 argv。"""
    from app.utils.config_file import apply_runtime_config, merge_runtime_config
    from app.utils.arg_schema import build_parser
    from app.runtime.assembly import load_offline

    args = merge_runtime_config(build_parser().parse_args([] if argv is None else argv))
    apply_runtime_config(args)
    service, _ = load_offline(args)
    return service
