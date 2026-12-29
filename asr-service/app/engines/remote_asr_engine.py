"""单块 HTTP 转写。可选 OpenAI verbose_json，起止为上传音频内的秒数。"""
import io
import math
from pathlib import Path

import httpx
import soundfile as sf

from app.engines.asr_result import ASRResult, BackendCapabilities, TranscriptionError, WordTime, from_qwen_text
from app.utils.language import to_engine_language, to_iso_language


class RemoteASRError(TranscriptionError):
    """可向任务调用方公开的上游错误，不含服务地址、密钥或响应正文。"""


class RemoteASREngine:
    is_remote = True

    def __init__(self, base_url: str, model: str, api_key: str | None, timeout: float,
                 *, word_timestamps: bool = False):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("remote_timeout 必须是有限正数")
        url = httpx.URL(base_url or "")
        if url.scheme not in ("https", "http") or not url.host:
            raise ValueError("remote_base_url 必须是含主机名的 HTTP(S) 地址")
        if not model.strip():
            raise ValueError("remote_model 不能为空")
        # /models 仅验证别名，词时间协议由部署方明确启用。
        self.capabilities = BackendCapabilities(word_timestamps=word_timestamps, punctuation=None)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.timeout = timeout

    @property
    def align_enabled(self):
        return self.capabilities.word_timestamps

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            with httpx.Client(headers=self._headers, timeout=self.timeout, trust_env=False) as client:
                response = client.request(method, self.base_url + path, **kwargs)
                response.raise_for_status()
        except httpx.TimeoutException:
            raise RemoteASRError("远端 ASR 请求超时") from None
        except httpx.HTTPStatusError as exc:
            raise RemoteASRError(f"远端 ASR 返回 HTTP {exc.response.status_code}") from None
        except httpx.RequestError:
            raise RemoteASRError("远端 ASR 连接失败") from None

        try:
            payload = response.json()
        except ValueError:
            raise RemoteASRError("远端 ASR 响应格式错误") from None
        if not isinstance(payload, dict):
            raise RemoteASRError("远端 ASR 响应格式错误")
        return payload

    def load(self):
        models = self._request("GET", "/models").get("data")
        if not isinstance(models, list):
            raise RemoteASRError("远端 ASR 模型清单格式错误")
        if not any(isinstance(model, dict) and model.get("id") == self.model for model in models):
            raise ValueError("上游未提供配置的 remote_model")

    def transcribe(self, audio_path: str, language: str | None = None, *, with_words=True) -> ASRResult:
        with open(audio_path, "rb") as audio:
            return self._transcribe(audio, Path(audio_path).name, language, audio_path, with_words)

    def transcribe_array(self, samples, sample_rate, language=None, chunk_id=None) -> ASRResult:
        with io.BytesIO() as audio:
            sf.write(audio, samples, sample_rate, format="WAV", subtype="PCM_16")
            audio.seek(0)
            return self._transcribe(audio, "segment.wav", language, chunk_id, False)

    def _transcribe(self, audio, filename, language, chunk_id, with_words) -> ASRResult:
        data = {"model": self.model}
        hint = to_iso_language(language)
        if hint:
            data["language"] = hint
        if with_words and self.capabilities.word_timestamps:
            data.update({"response_format": "verbose_json", "timestamp_granularities[]": "word"})
        payload = self._request("POST", "/audio/transcriptions", data=data,
                                files={"file": (filename, audio, "audio/wav")})
        text = payload.get("text")
        if not isinstance(text, str):
            raise RemoteASRError("远端 ASR 转写响应格式错误")
        parsed = from_qwen_text(text, chunk_id)
        detected = to_engine_language(payload.get("language")) or to_engine_language(parsed.language)
        words = _parse_words(payload.get("words")) if with_words else None
        return ASRResult(parsed.text, detected, words, chunk_id)


def _parse_words(items):
    """只接收已验证的 word/start/end。任一条损坏则整块留给对齐器补齐。"""
    if not isinstance(items, list) or not items:
        return None
    words = []
    for item in items:
        if not isinstance(item, dict):
            return None
        token, start, end = item.get("word"), item.get("start"), item.get("end")
        if not isinstance(token, str) or not token.strip():
            return None
        if not all(type(t) in (int, float) and math.isfinite(t) for t in (start, end)):
            return None
        words.append(WordTime(token.strip(), start, end))
    return tuple(words)
