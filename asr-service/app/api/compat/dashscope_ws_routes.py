"""DashScope 实时识别兼容 WS（/compat/dashscope/api-ws/v1/inference、/realtime）。

`/inference` 为 Paraformer 协议（header/payload 信封）；`/realtime` 为
Qwen3-ASR-Flash-Realtime 协议（与 DashScope 官方 `/api-ws/v1/realtime` 同构）。
两者复用 ws_bridge 骨架，仅提供信封翻译 adapter。Paraformer 每句 final →
`result-generated`（sentence_end=true，整句）；vLLM 和远端增量的累计 partial → 中间
`result-generated`（sentence_end=false），route B 无逐字增量故只发 final。sentence 带
sentence_id：每个任务从 1 递增，同一句的 partial/final 共用。支持连接复用：task-finished
后可再 run-task 起新会话。
"""
import base64
import binascii
import json
import logging
from uuid import uuid4

from fastapi import APIRouter, WebSocket

import app.config as cfg
from app.api.compat.mappers import (
    final_to_dashscope_result,
    partial_to_dashscope_result,
    to_engine_language,
)
from app.api.compat.realtime_transcription import RealtimeTranscriptionAdapter
from app.api.compat.ws_bridge import run_compat_ws
from app.utils.validation import MAX_END_SILENCE_RANGE

logger = logging.getLogger(__name__)


# 协议别名，不会改变进程启动时加载的模型。
_DEFAULT_QWEN_MODEL = "qwen3-asr-flash-realtime"
_QWEN_MODELS = {
    _DEFAULT_QWEN_MODEL,
    "qwen3-asr-flash-realtime-2025-10-27",
    "qwen3-asr-flash-realtime-2026-02-10",
}


def _map_run_task(obj: dict) -> dict:
    """DashScope run-task → StreamSession.configure 的 cfg_msg。"""
    params = (obj.get("payload") or {}).get("parameters") or {}
    cfg_msg = {}
    if params.get("sample_rate") is not None:
        cfg_msg["audio_fs"] = params["sample_rate"]
    hints = params.get("language_hints")
    engine_lang = to_engine_language(hints[0] if hints else None)
    if engine_lang is not None:
        cfg_msg["language"] = engine_lang
    return cfg_msg


class DashScopeRealtimeAdapter:
    """每连接一个实例：持有当前 task_id。支持连接复用（多轮 run-task）。"""

    reusable = True

    def __init__(self):
        self._task_id = None
        self._sentence_id = 1

    async def on_open(self, ws: WebSocket, backend):
        # DashScope 不在连接建立时发消息；等 run-task 后回 task-started
        pass

    def classify(self, m: dict):
        if m.get("bytes") is not None:
            return ("audio", m["bytes"])
        text = m.get("text")
        if not text:
            return ("ignore", None)
        try:
            obj = json.loads(text)
        except (ValueError, TypeError):
            return ("ignore", None)
        action = (obj.get("header") or {}).get("action")
        if action == "run-task":
            self._task_id = (obj.get("header") or {}).get("task_id") or uuid4().hex
            return ("configure", _map_run_task(obj))
        if action == "finish-task":
            return ("end", None)
        return ("ignore", None)

    async def on_configured(self, ws: WebSocket, warnings):
        self._sentence_id = 1
        if warnings:
            logger.info(f"[compat-ws/dashscope] 忽略未启用参数: {', '.join(warnings)}")
        await ws.send_json({
            "header": {"task_id": self._task_id, "event": "task-started", "attributes": {}},
            "payload": {},
        })

    def translate_partials(self, partial: dict):
        # R2：vLLM 和远端增量的累计 partial → 中间 result-generated(sentence_end=false)。
        # DashScope 中间结果本就累计，无需 diff，干净直发。route B 不产 partial 故不触发。
        event = partial_to_dashscope_result(partial, self._task_id)
        event["payload"]["output"]["sentence"]["sentence_id"] = self._sentence_id
        return [event]

    def translate_finals(self, final: dict):
        event = final_to_dashscope_result(final, self._task_id)
        event["payload"]["output"]["sentence"]["sentence_id"] = self._sentence_id
        # 同一句的 partial/final 共用编号；完成后才递增，避免客户端覆盖前句。
        self._sentence_id += 1
        return [event]

    def translate_error(self, code: str, message: str, *, fatal: bool = False):
        return {
            "header": {
                "task_id": self._task_id,
                "event": "task-failed",
                "error_code": code,
                "error_message": message,
                "attributes": {},
            },
            "payload": {},
        }

    async def on_finish(self, ws: WebSocket):
        await ws.send_json({
            "header": {"task_id": self._task_id, "event": "task-finished", "attributes": {}},
            "payload": {"output": {}, "usage": None},
        })
        # 清空，避免连接复用时两轮之间的错误事件误用上一轮 task_id
        self._task_id = None


class QwenASRRealtimeAdapter(RealtimeTranscriptionAdapter):
    """DashScope Qwen 实时转写，按会话配置接收 base64 PCM16。"""

    def __init__(self):
        super().__init__(audio_fs=16000)
        self._model = _DEFAULT_QWEN_MODEL
        self._language = None
        self._silence_duration_ms = None
        self._session_id = f"sess_{uuid4().hex}"

    def _session_payload(self) -> dict:
        return {
            "id": self._session_id,
            "object": "realtime.session",
            "model": self._model,
            "modalities": ["text"],
            "input_audio_format": "pcm16",
            "sample_rate": self._audio_fs,
            "input_audio_transcription": {"language": self._language} if self._language else {},
            "turn_detection": self._turn_detection,
        }

    async def on_open(self, ws: WebSocket, backend):
        model = ws.query_params.get("model", _DEFAULT_QWEN_MODEL)
        if model not in _QWEN_MODELS:
            await ws.send_json(self.translate_error("invalid_model", "不支持的 Qwen 实时转写模型"))
            await ws.close(code=1008)
            return False
        self._model = model
        await ws.send_json({
            "event_id": self._event_id(), "type": "session.created", "session": self._session_payload(),
        })

    def classify(self, m: dict):
        if m.get("bytes") is not None:
            return ("error", self.translate_error("invalid_value", "请使用 JSON 发送 base64 PCM16"))
        try:
            obj = json.loads(m.get("text") or "")
        except ValueError:
            obj = None
        if not isinstance(obj, dict):
            return ("error", self.translate_error("invalid_value", "事件必须为 JSON 对象"))
        t = obj.get("type")
        if t == "session.update":
            return ("configure", obj)
        if t == "input_audio_buffer.append":
            return self._decode_audio(obj)
        if t == "input_audio_buffer.commit":
            return ("flush", None)
        if t == "session.finish":
            return ("end", None)
        return ("ignore", None)

    def _decode_audio(self, obj):
        def reject(code, message):
            event = self.translate_error(code, message)
            event["error"]["param"] = "audio"
            if isinstance(obj.get("event_id"), str):
                event["error"]["event_id"] = obj["event_id"]
            return ("error", event)

        encoded = obj.get("audio")
        if not isinstance(encoded, str) or not encoded:
            return reject("invalid_value", "audio 必须为非空 base64 字符串")
        limit = cfg.STREAM_MAX_FRAME_BYTES
        # 每组 4 个字符表示至多 3 字节。最后一组的填充会影响实际长度。
        if len(encoded) > 4 * ((limit + 2) // 3):
            return reject("frame_too_large", f"单帧超过上限 {limit} 字节")
        try:
            pcm = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            return reject("invalid_value", "audio 必须是有效的 base64")
        if len(pcm) > limit:
            return reject("frame_too_large", f"单帧超过上限 {limit} 字节")
        if not pcm or len(pcm) % 2:
            return reject("invalid_value", "audio 必须包含完整的 PCM16 样本")
        return ("audio", pcm)

    @property
    def allow_silent_update(self) -> bool:
        # 自动模式禁止手动 commit，静音期间可在后端确认没有待识别语音后更新配置。
        return self._turn_detection is not None and not self._speaking

    def prepare_config(self, obj):
        """只在消费到 session.update 后更新状态，省略的字段沿用上次配置。"""
        sess = obj.get("session", {})
        if not isinstance(sess, dict):
            raise ValueError("session 必须为对象")
        if sess.get("input_audio_format", "pcm") not in ("pcm", "pcm16"):
            raise ValueError("input_audio_format 仅支持 pcm 或 pcm16")
        rate = sess.get("sample_rate", self._audio_fs)
        if not isinstance(rate, int) or rate not in (8000, 16000):
            raise ValueError("sample_rate 仅支持 8000 或 16000")
        transcription = sess.get("input_audio_transcription", {})
        if not isinstance(transcription, dict):
            raise ValueError("input_audio_transcription 必须为对象")
        language = transcription.get("language", self._language)
        config = {"audio_fs": rate, "emit_vad_events": True}
        if "language" in transcription or language is not None:
            engine_lang = to_engine_language(language)
            if not isinstance(language, str) or engine_lang is None:
                raise ValueError("不支持的 input_audio_transcription.language")
            config["language"] = engine_lang

        detection = sess.get("turn_detection", self._turn_detection)
        if detection is not None:
            if not isinstance(detection, dict) or detection.get("type") != "server_vad":
                raise ValueError("turn_detection 仅支持 server_vad 或 null")
            if "silence_duration_ms" in detection:
                ms = detection["silence_duration_ms"]
                lo, hi = MAX_END_SILENCE_RANGE
                if type(ms) is not int or not lo <= ms <= hi:
                    raise ValueError(f"silence_duration_ms 必须是 {lo} 到 {hi} 的整数")
                self._silence_duration_ms = ms
            # 后端切换模式后仍保留尾静音设置。只回显本地生效的参数。
            detection = {"type": "server_vad"}
            if self._silence_duration_ms is not None:
                config["max_end_silence_ms"] = self._silence_duration_ms
                detection["silence_duration_ms"] = self._silence_duration_ms
        self._turn_detection = detection
        self._language = language
        self._set_audio_fs(rate)
        self.has_audio = False  # 静音计入会话时钟，但不带入新配置的第一次提交。
        return config

    async def on_configured(self, ws: WebSocket, warnings):
        if warnings:
            if "language" in warnings:
                self._language = None  # 远端增量仅支持自动识别，不回显未生效的语言提示。
            logger.info(f"[compat-ws/qwen] 忽略未启用参数: {', '.join(warnings)}")
        await ws.send_json({
            "event_id": self._event_id(), "type": "session.updated", "session": self._session_payload(),
        })

    async def on_commit(self, ws: WebSocket) -> bool:
        if self._turn_detection is not None and self.has_audio:
            await ws.send_json(self.translate_error(
                "invalid_value", "手动 commit 需要设置 turn_detection 为 null"))
            return False
        return await super().on_commit(ws)

    def _transcription(self, kind, item_id, **fields):
        event = {
            "event_id": self._event_id(),
            "type": f"conversation.item.input_audio_transcription.{kind}",
            "item_id": item_id,
            "content_index": 0,
            **fields,
        }
        if self._language:
            event["language"] = self._language
        return event

    def translate_partials(self, partial: dict):
        if self._turn_detection is None or self._committed:
            return []
        # 累计结果可能修订，全部放进 stash，客户端每次用 text + stash 刷新。
        return [self._transcription("text", self._ensure_item(), text="", stash=partial["text"])]

    def _completed_event(self, final, item_id):
        return self._transcription("completed", item_id, transcript=final.get("text", ""))

    def translate_error(self, code: str, message: str, *, fatal: bool = False):
        return {
            "event_id": self._event_id(),
            "type": "error",
            "error": {
                "type": "server_error" if fatal and code != "invalid_config" else "invalid_request_error",
                "code": code,
                "message": message,
            },
        }

    async def on_finish(self, ws: WebSocket):
        # 手动模式下如有未提交的语音则收尾。单纯静音或已提交的尾部不创建空 item。
        if self._segments or self._committed:
            for event in self._complete({"text": "".join(self._segments)}):
                await ws.send_json(event)
        await ws.send_json({
            "event_id": self._event_id(), "type": "session.finished", "session": {"id": self._session_id},
        })
        await ws.close(code=1000)


def build_dashscope_ws_router(prefix: str = "/compat/dashscope/api-ws/v1") -> APIRouter:
    r = APIRouter(prefix=prefix)

    @r.websocket("/inference")
    async def dashscope_realtime(ws: WebSocket):
        await run_compat_ws(ws, DashScopeRealtimeAdapter())

    # Qwen3-ASR-Flash-Realtime（DashScope 官方 /api-ws/v1/realtime 同路径）
    @r.websocket("/realtime")
    async def dashscope_qwen_realtime(ws: WebSocket):
        await run_compat_ws(ws, QwenASRRealtimeAdapter())

    return r
