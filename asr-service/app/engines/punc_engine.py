import logging
import re
import sys
import threading

# Python 3.12+ distutils compatibility for funasr
if sys.version_info >= (3, 12):
    from packaging.version import Version
    import types
    distutils = types.ModuleType("distutils")
    distutils.version = types.ModuleType("distutils.version")
    distutils.version.LooseVersion = Version
    sys.modules["distutils"] = distutils
    sys.modules["distutils.version"] = distutils.version

from funasr import AutoModel
from funasr.models.ct_transformer.model import CTTransformer  # noqa: F401, trigger registration
from app.utils.model_manager import ensure_model_modelscope
from app.config import MODEL_LOCAL_MAP, MODELSCOPE_ONLY_REPO_MAP

logger = logging.getLogger(__name__)


class PuncEngine:
    """CT-Transformer 标点恢复引擎（始终使用 PyTorch 后端）"""

    BACKEND = "pytorch"

    def __init__(self):
        self._model_key = "punc"
        self._model = None
        # funasr AutoModel.generate 非线程安全：离线管线与实时会话共用此推理锁
        self._infer_lock = threading.Lock()

    def load(self):
        local_dir = MODEL_LOCAL_MAP[self._model_key]
        repo_id = MODELSCOPE_ONLY_REPO_MAP[self._model_key]
        ensure_model_modelscope(repo_id, local_dir)

        self._model = AutoModel(
            model=local_dir,
            model_revision="v2.0.4",
            device="cpu",
            disable_update=True,
        )
        logger.info(f"标点模型已加载 (PyTorch): {local_dir}")

    def restore(self, text: str) -> str:
        """对文本补充标点符号"""
        if self._model is None:
            raise RuntimeError("标点模型未加载，请先调用 load()")

        if not text or not text.strip():
            return text

        with self._infer_lock:
            res = self._model.generate(input=text)
        if not res or not res[0].get("text"):
            return text
        # CT-Transformer 会在原有逗号后再插入逗号，并在英文句首带空格。
        restored = res[0]["text"].strip()
        return re.sub(r"([，,。；;！？!?、])\1+", lambda m: m[0] if m[0] in text else m[1], restored)

    def unload(self):
        self._model = None
        logger.info("标点模型已卸载")

    @property
    def is_loaded(self) -> bool:
        return self._model is not None
