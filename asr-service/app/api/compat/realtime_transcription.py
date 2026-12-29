"""OpenAI 和 DashScope Qwen 共享的实时转写生命周期。"""
from uuid import uuid4

from fastapi import WebSocket


class RealtimeTranscriptionAdapter:
    """每连接一份状态，只有消费队列可推进音频时钟、断句和提交。"""

    reusable = False

    def __init__(self, audio_fs: int):
        self._item_seq = 0
        self._audio_fs = audio_fs
        self._audio_bytes = 0
        self._time_offset_ms = 0
        self.has_audio = False
        self._speaking = False
        self._segments = []
        self._last_partial = ""    # 当前句已下发的累计 partial 文本
        # VAD/commit 生命周期状态：同一句的 speech_started → speech_stopped →
        # committed → item.created → completed 必须共用同一个 item_id。
        self._cur_item_id = None
        self._prev_item_id = None
        self._committed = False
        self._turn_detection = {"type": "server_vad"}

    def _set_audio_fs(self, rate):
        # session.configure 会重置后端时钟，外部时间轴在整个连接内连续。
        self._time_offset_ms += self._audio_ms
        self._audio_bytes = 0
        self._audio_fs = rate

    @staticmethod
    def _event_id() -> str:
        return f"event_{uuid4().hex}"

    def _ensure_item(self) -> str:
        if self._cur_item_id is None:
            self._cur_item_id = f"item_{self._item_seq}"
            self._item_seq += 1
            self._committed = False
        return self._cur_item_id

    def _commit_events(self, item_id: str) -> list[dict]:
        """committed + item.created（每句只发一次）。"""
        if self._committed:
            return []
        self._committed = True
        prev = self._prev_item_id
        return [
            {
                "type": "input_audio_buffer.committed",
                "event_id": self._event_id(),
                "previous_item_id": prev,
                "item_id": item_id,
            },
            {
                "type": "conversation.item.created",
                "event_id": self._event_id(),
                "previous_item_id": prev,
                "item": {
                    "id": item_id,
                    "object": "realtime.item",
                    "type": "message",
                    "status": "completed",
                    "role": "user",
                    "content": [{"type": "input_audio", "transcript": None}],
                },
            },
        ]

    def translate_vad_start(self, f: dict):
        if self._turn_detection is None or self._committed or self._speaking:
            return []
        self._speaking = True
        self.has_audio = True
        item_id = self._ensure_item()
        return [{
            "type": "input_audio_buffer.speech_started",
            "event_id": self._event_id(),
            "audio_start_ms": self._time_offset_ms + int(f.get("start") or 0),
            "item_id": item_id,
        }]

    def translate_vad_end(self, f: dict):
        # turn_detection=null 关闭服务端 VAD，不下发 speech 事件。
        if self._turn_detection is None:
            return []
        item_id = self._ensure_item()
        if self._committed:
            # 客户端已手动 commit 并收到回执；迟到的 VAD end 不再补发 speech_stopped，
            # 避免 committed 之后又出现 speech_stopped 的乱序事件。
            return []
        self._speaking = False
        events = [{
            "type": "input_audio_buffer.speech_stopped",
            "event_id": self._event_id(),
            "audio_end_ms": self._time_offset_ms + int(f.get("end") or 0),
            "item_id": item_id,
        }]
        events.extend(self._commit_events(item_id))
        return events

    def on_audio(self, size: int):
        self.has_audio = True
        self._audio_bytes += size

    @property
    def _audio_ms(self):
        return self._audio_bytes * 1000 // (2 * self._audio_fs)  # 单声道 PCM16

    async def on_commit(self, ws: WebSocket) -> bool:
        """客户端 commit 回执；队列已处理此前音频，空缓冲返回错误。"""
        if not self.has_audio:
            await ws.send_json(self.translate_error(
                "input_audio_buffer_commit_empty", "Error committing input audio buffer: buffer is empty."))
            return False
        # 客户端主动截断语音时，先闭合已下发的 speech_started，再确认提交。
        if self._speaking:
            events = self.translate_vad_end({"end": self._audio_ms})
        else:
            events = self._commit_events(self._ensure_item())
        for ev in events:
            await ws.send_json(ev)
        return True

    def finish_commit(self):
        if not self._committed:
            return []  # 自动模式的 flush 已经发出 final
        # 无有效语音也是已提交的 item，必须给出终态，不能沿用到下一句。
        return self._complete({"text": "".join(self._segments)})

    def transcription_failed(self):
        if not self._committed:
            return self.translate_error("feed_failed", "音频处理失败", fatal=True)
        return {
            "type": "conversation.item.input_audio_transcription.failed",
            "event_id": self._event_id(),
            "item_id": self._cur_item_id,
            "content_index": 0,
            "error": {"type": "server_error", "code": "transcription_failed", "message": "转写失败"},
        }

    def translate_finals(self, final: dict):
        if self._turn_detection is None:
            text = final.get("text", "")
            if text:
                # 拉丁字母分词，中文片段直接相接。
                if (self._segments and self._segments[-1][-1].isascii()
                        and not self._segments[-1][-1].isspace() and text[0].isascii() and text[0].isalnum()):
                    text = " " + text
                self._segments.append(text)
            return []
        return self._complete(final)

    def _complete(self, final):
        item_id = self._ensure_item()
        # 长句兜底切分/未走 VAD end 的 flush 路径：补发 committed，保证客户端能收到回执。
        events = self._commit_events(item_id)
        events.append(self._completed_event(final, item_id))
        self._segments.clear()
        self.has_audio = False
        self._speaking = False
        self._prev_item_id = item_id
        self._cur_item_id = None
        self._committed = False
        self._last_partial = ""              # 本句结束 → 下一句 delta 基准归零
        return events
