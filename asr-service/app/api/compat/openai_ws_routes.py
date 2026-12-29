"""OpenAI Realtime transcription 兼容 WS（/compat/openai/v1/realtime）。

自动模式按 VAD 断句。手动模式仍由后端分段解码，但只在 commit 时提交一个 item。
信封以 GA transcription session 为准，session.update 同时接受 GA / beta 字段路径。
"""
import base64
import json
import logging
from uuid import uuid4

from fastapi import APIRouter, WebSocket

from app.api.compat.mappers import (
    final_to_openai_completed,
    partial_to_openai_delta,
    to_engine_language,
)
from app.api.compat.realtime_transcription import RealtimeTranscriptionAdapter
from app.api.compat.ws_bridge import run_compat_ws

logger = logging.getLogger(__name__)


def _map_session_update(obj: dict, default_rate=24000) -> dict:
    """OpenAI session.update → StreamSession.configure 的 cfg_msg（兼容 GA / beta 字段路径）。"""
    sess = obj.get("session") or {}
    # GA: session.audio.input.{format.rate, transcription.language}
    audio_in = (sess.get("audio") or {}).get("input") or {}
    rate = (audio_in.get("format") or {}).get("rate")
    lang = (audio_in.get("transcription") or {}).get("language")
    # beta: session.input_audio_transcription.language（无显式 rate）
    if lang is None:
        lang = (sess.get("input_audio_transcription") or {}).get("language")
    cfg_msg = {}
    # OpenAI Realtime pcm16 惯例 24kHz；客户端未声明 rate 时按此默认（本服务内部重采样到 16k）
    cfg_msg["audio_fs"] = rate if rate is not None else default_rate
    # 让后端额外上抛 VAD start/end 帧，用于 speech_started / speech_stopped 事件
    cfg_msg["emit_vad_events"] = True
    engine_lang = to_engine_language(lang)
    if engine_lang is not None:
        cfg_msg["language"] = engine_lang
    return cfg_msg


class OpenAIRealtimeAdapter(RealtimeTranscriptionAdapter):
    _completed_event = staticmethod(final_to_openai_completed)

    def __init__(self):
        super().__init__(audio_fs=24000)
        self._turn_detection_path = "unspecified"

    async def on_open(self, ws: WebSocket, backend):
        await ws.send_json({
            "type": "session.created",
            "session": {
                "id": f"sess_{uuid4().hex}",
                "object": "realtime.transcription_session",
                "expires_at": 0,
                "input_audio_format": "pcm16",
                "input_audio_transcription": {"model": "qwen3-asr"},
                "turn_detection": {"type": "server_vad"},
            },
        })

    def classify(self, m: dict):
        if m.get("bytes") is not None:
            return ("ignore", None)              # OpenAI 音频走 base64-in-JSON，不收二进制
        text = m.get("text")
        if not text:
            return ("ignore", None)
        try:
            obj = json.loads(text)
        except (ValueError, TypeError):
            return ("ignore", None)
        t = obj.get("type")
        if t == "session.update":
            # 配置也按到达顺序交给消费者，不能在收包时改变前面音频的模式。
            return ("configure", obj)
        if t == "input_audio_buffer.append":
            b64 = obj.get("audio")
            if not b64:
                return ("ignore", None)
            try:
                return ("audio", base64.b64decode(b64))
            except Exception:
                logger.warning("[compat-ws/openai] base64 解码失败，忽略该帧")
                return ("ignore", None)
        if t == "input_audio_buffer.commit":
            return ("flush", None)
        return ("ignore", None)

    def prepare_config(self, obj):
        sess = obj.get("session") or {}
        audio_in = (sess.get("audio") or {}).get("input") or {}
        if "turn_detection" in audio_in:
            self._turn_detection = audio_in["turn_detection"]
            self._turn_detection_path = "ga"
        elif "turn_detection" in sess:
            self._turn_detection = sess["turn_detection"]
            self._turn_detection_path = "beta"
        if self._turn_detection is not None and (
                not isinstance(self._turn_detection, dict)
                or self._turn_detection.get("type") != "server_vad"):
            raise ValueError("turn_detection 仅支持 server_vad 或 null")
        cfg_msg = _map_session_update(obj, self._audio_fs)
        try:
            self._set_audio_fs(int(cfg_msg["audio_fs"]))
        except (TypeError, ValueError):
            raise ValueError("format.rate 必须为有效采样率") from None
        return cfg_msg

    async def on_configured(self, ws: WebSocket, warnings):
        if warnings:
            logger.info(f"[compat-ws/openai] 忽略未启用参数: {', '.join(warnings)}")
        # 回显服务端采用的采样率，客户端据此可检测与实发 PCM 的不一致（未声明 rate 时为默认 24000）
        # transcription session 默认使用 GA 结构；若客户端使用 beta 路径，则按 beta 回显。
        session = {
            "object": "realtime.transcription_session",
            "audio": {"input": {"format": {"type": "audio/pcm", "rate": self._audio_fs}}},
        }
        if self._turn_detection_path == "beta":
            session["turn_detection"] = self._turn_detection
        else:
            session["audio"]["input"]["turn_detection"] = self._turn_detection
        await ws.send_json({"type": "session.updated", "session": session})

    def translate_partials(self, partial: dict):
        # R2 best-effort：vLLM partial 是累计且可修订，OpenAI delta 要增量片段。仅纯追加时取
        # 新增后缀作 delta（与即将到来的 completed 共用同一 item_id）；修订帧跳过 delta，
        # 权威全文以 completed 为准。route B 不产 partial 故不触发。
        if self._turn_detection is None:
            return []  # 多个内部片段可能修订，手动模式以整次提交的全文为准
        new = partial.get("text", "")
        old = self._last_partial
        if not new.startswith(old):
            return []                        # 非纯追加（修订）→ 不发误导性增量
        delta = new[len(old):]
        if not delta:
            return []
        self._last_partial = new
        return [partial_to_openai_delta(delta, self._ensure_item())]

    def translate_error(self, code: str, message: str, *, fatal: bool = False):
        return {
            "type": "error",
            "error": {
                "type": "server_error" if fatal else "invalid_request_error",
                "code": code,
                "message": message,
            },
        }

    async def on_finish(self, ws: WebSocket):
        # OpenAI 无显式结束事件（靠 VAD 自动产 completed / 连接关闭），无需额外消息
        pass


def build_openai_ws_router(prefix: str = "/compat/openai/v1") -> APIRouter:
    r = APIRouter(prefix=prefix)

    @r.websocket("/realtime")
    async def openai_realtime(ws: WebSocket):
        await run_compat_ws(ws, OpenAIRealtimeAdapter())

    return r
