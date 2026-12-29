# Compatibility APIs (OpenAI / Alibaba Cloud DashScope)

[← API v2 Overview](v2_EN.md) ｜ [中文](compat.md) | **English**

Drop-in compatibility shims for clients already built against the **OpenAI** or **Alibaba Cloud DashScope (Paraformer)** speech ecosystems: just point the SDK's base url at this service's `/compat/...` prefix — no business-code changes. The compat layer is an adapter shim that reuses the existing transcription pipeline and task queue, fully isolated from the native `/v1` and `/v2`.

> Compat APIs are **off by default**; enable them explicitly at startup:
> ```bash
> # standard mode: offline + realtime (realtime also needs --enable-stream)
> python -m app.main --enable-openai-api --enable-dashscope-api --enable-stream --api-key sk-xxx
> # vLLM mode (--serve-mode vllm): streaming always on, realtime compat auto-mounts — no --enable-stream
> python -m app.main --serve-mode vllm --enable-openai-api --enable-dashscope-api --api-key sk-xxx
> ```

**Design principle**: honest degradation — capabilities this service lacks (translation, temperature, prompt, hotwords, per-token deltas, etc.) are **explicitly ignored/warned or rejected, never silently faked**.

## Documentation map

The compat APIs are split by upstream ecosystem into two sub-documents:

| Sub-document | Contents |
|--------------|----------|
| [OpenAI Compatibility API](compat/openai_EN.md) | Transcription `POST /audio/transcriptions`, SSE streaming, translation (501), models, realtime `WS /realtime`, OpenAI error codes |
| [DashScope Compatibility API](compat/dashscope_EN.md) | Recorded-file recognition (submit / poll / second-hop), realtime `WS /inference`, DashScope error codes |

This page covers cross-ecosystem common ground: client pointing, authentication, capability cheatsheet, and compat-vs-native tradeoffs.

## 1. Pointing clients at this service

Both upstream SDKs support overriding the base url — point it at this service's `/compat/...` prefix:

| Upstream | Setting | Target |
|------|--------|------|
| OpenAI Python SDK | `OpenAI(base_url=...)` | `http://<host>:8765/compat/openai/v1` |
| OpenAI realtime | ws base | `ws://<host>:8765/compat/openai/v1` |
| DashScope SDK | `dashscope.base_http_api_url` | `http://<host>:8765/compat/dashscope/api/v1` |
| DashScope realtime (Paraformer) | `dashscope.base_websocket_api_url` | `ws://<host>:8765/compat/dashscope/api-ws/v1` |
| DashScope realtime (Qwen3-ASR-Flash-Realtime) | WebSocket URL | `ws://<host>:8765/compat/dashscope/api-ws/v1/realtime?model=qwen3-asr-flash-realtime` |

Sub-paths after the prefix are preserved verbatim (hardcoded by the SDKs), so compat paths never collide with `/v1` or `/v2`.

### DashScope Qwen3-ASR-Flash-Realtime WebSocket

- **Endpoint**: `WS /compat/dashscope/api-ws/v1/realtime`; query parameter `model` defaults to `qwen3-asr-flash-realtime` and accepts Qwen ASR model names only.
- **Authentication**: uses the compat authentication rules. With `--api-key`, send `Authorization: Bearer <api-key>` or `?token=<api-key>`.
- **Upstream protocol source**: adapts the Qwen3-ASR-Flash-Realtime event protocol of DashScope's official `wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime` endpoint; the official URL and model identify the protocol being mirrored. The endpoint lets Qwen realtime clients connect to this service and transcribes audio with its local streaming ASR engine. It does not proxy to DashScope Cloud, consume DashScope quota, or require a DashScope API key.
- **Relationship to Paraformer `/inference`**: `/inference` uses the `run-task`/`finish-task` envelope; `/realtime` uses Qwen realtime events. They create separate sessions but share this service's injected streaming backend, authentication, and capacity control. Both realtime routes use the existing `--enable-dashscope-api` switch (standard mode also requires `--enable-stream`; streaming is always enabled in vLLM mode).
- **Differences from OpenAI Realtime**: this endpoint uses DashScope Qwen fields: `session.sample_rate`, `session.finish`, `session.finished`, and intermediate text in `text`/`stash` of `conversation.item.input_audio_transcription.text`. The OpenAI endpoint uses OpenAI GA transcription fields and session lifecycle.
- **Event sequence**: connection → `session.created`; client `session.update` → `session.updated`; audio is base64 PCM16 in `input_audio_buffer.append`; recognition can emit `input_audio_buffer.speech_started` and `conversation.item.input_audio_transcription.text` (vLLM partials); sentence completion emits `speech_stopped`, `input_audio_buffer.committed`, `conversation.item.created`, and `conversation.item.input_audio_transcription.completed`; `session.finish` → `session.finished`. Errors use an `error` event; an invalid model closes with code 1008. Empty-buffer commit uses `input_audio_buffer_commit_empty`, matching the OpenAI Realtime error code (Qwen docs specify that empty-buffer commit is an error but do not define a distinct code); invalid and oversized base64 audio frames return `invalid_value` and `frame_too_large`, respectively.

## 2. Authentication

When the service is started with `--api-key`, all compat endpoints require `Authorization: Bearer <api-key>` (matching both SDKs' default behaviour). Realtime WS also accepts the query param `?token=<api-key>`. Without an api-key, requests pass through (not recommended in production).

## Capabilities & limits

| Capability | OpenAI compat | DashScope compat |
|------|------------|---------------|
| Offline transcription | ✅ transcriptions | ✅ recorded-file recognition |
| Local file upload | ✅ multipart | ❌ file_urls only (URLs) |
| Word-level timestamps | ✅ verbose_json + word | ✅ words[] |
| Speaker diarization | ➖ (no OpenAI field) | ✅ diarization_enabled |
| Translation | ❌ 501 | ➖ n/a |
| HTTP streaming | ✅ stream=true (SSE) | ➖ n/a |
| Realtime whole-sentence | ✅ completed | ✅ result-generated |
| Realtime per-token delta | ✅ delta (vLLM mode only, best-effort) | ✅ intermediate results (vLLM mode only) |
| Confidence/logprob | ➖ placeholder | ➖ not provided |
| Prompt/temperature/hotwords/disfluency | ❌ ignored | ❌ ignored |

> The realtime rows (last two above) differ by serving mode: **standard** (VAD-offline) needs `--enable-stream` and emits only whole-sentence finals, no per-token increments; **vLLM** (`--serve-mode vllm`, native streaming) has streaming always on, mounts realtime compat with the compat switches (**no `--enable-stream` needed**), and emits per-token increments — DashScope intermediate `result-generated` (`sentence_end:false`) is naturally cumulative and forwarded cleanly; OpenAI `…delta` is **best-effort** (partials are cumulative and may be revised, so only a pure append yields a delta suffix, revision frames are skipped, and the authoritative full text is still the `…completed` event).

## Realtime transcription lifecycle events (OpenAI Realtime)

`WS /compat/openai/v1/realtime?intent=transcription` supports the transcription events below. The same `item_id` is shared across `speech_started` → `speech_stopped` → `committed` → `item.created` → `completed`, and a new id is allocated for the next utterance.

Server VAD (`turn_detection: {"type": "server_vad"}`):

```text
input_audio_buffer.speech_started                        # item_id=item_0
input_audio_buffer.speech_stopped                        # item_id=item_0
input_audio_buffer.committed                             # item_id=item_0
conversation.item.created                                # item.id=item_0
conversation.item.input_audio_transcription.completed    # item_id=item_0
```

Manual commit (the client sends `input_audio_buffer.commit`, usually with `turn_detection: null`):

```text
input_audio_buffer.committed                             # ack after prior audio processing, item_id=item_0
conversation.item.created                                # item.id=item_0
conversation.item.input_audio_transcription.completed    # item_id=item_0
```

Sending `input_audio_buffer.commit` with an empty buffer returns an `error` with code `input_audio_buffer_commit_empty` and does not create an item.

- Late or duplicate VAD ends do not emit a second `committed`, and never append `speech_stopped` after `committed`.
- `session.update` accepts both GA (`session.audio.input.turn_detection`) and beta (`session.turn_detection`) paths, and echoes `turn_detection` in `session.updated`.
- With `turn_detection: null`, the backend may split audio internally at speech boundaries or length limits. It combines these segments into a single item at commit. Manual turns emit no speech boundary events or deltas.
- The default is `server_vad`. Committing while speech is active emits `speech_stopped` before the receipt. The backend controls detection thresholds and silence duration. Additional VAD settings are echoed but do not override backend settings. Updates with pending audio return `invalid_config` and preserve the audio and settings.
- Committed audio with no recognized speech completes with an empty transcript. An inference failure after commitment emits `conversation.item.input_audio_transcription.failed` for that item and closes the connection. Wait for the terminal event before disconnecting.
- vLLM uses an energy threshold. Sustained loud background noise can trigger speech events and provisional deltas. Use `completed` for the final text.
- Only the OpenAI adapter enables internal VAD events. Native `/v2/asr/stream` clients cannot enable them.

## Compat vs native v2

- Need to **integrate an existing OpenAI/DashScope ecosystem** (SDKs, off-the-shelf clients) → use the compat APIs.
- Need this service's **full feature set** (voiceprint DB, task list/cancel, unified realtime envelope, per-request parameter overrides) → use native [API v2](v2_EN.md).
- Very long audio: the OpenAI sync endpoint is bounded by `--openai-sync-timeout`; for very long clips prefer the DashScope async compat or native v2 async.
