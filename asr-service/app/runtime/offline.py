"""同一组离线引擎只执行一次转写。任务可等待，直接调用不排队。"""
import threading


class OfflineBusy(RuntimeError):
    """当前离线推理名额已占用。"""


class OfflineRunner:
    def __init__(self, run):
        self._run = run
        self._slot = threading.Lock()

    @property
    def busy(self):
        return self._slot.locked()

    def direct(self, audio_path, **kwargs):
        if not self._slot.acquire(blocking=False):
            raise OfflineBusy("离线推理繁忙，请稍后重试或提交异步任务")
        try:
            if self._run is None:
                raise RuntimeError("离线服务已关闭")
            return self._run(audio_path, **kwargs)
        finally:
            self._slot.release()

    def queued(self, audio_path, *, cancelled, **kwargs):
        # 等待期间任务可能被取消或超时，不能在取得名额后继续推理。
        while not cancelled():
            if self._slot.acquire(timeout=0.1):
                try:
                    if not cancelled() and self._run is not None:
                        return self._run(audio_path, cancelled=cancelled, **kwargs)
                    return None
                finally:
                    self._slot.release()

    def close(self):
        # HTTP 断连或任务进入终态不代表底层推理已退出。
        with self._slot:
            self._run = None
