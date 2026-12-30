# Compatibility APIs (OpenAI / Alibaba Cloud DashScope)

[← API v2 Overview](v2_EN.md) ｜ [中文](compat.md) | **English**

Drop-in compatibility shims for clients already built against the **OpenAI** or **Alibaba Cloud DashScope (Paraformer and Qwen realtime)** speech ecosystems: just point the SDK's base url at this service's `/compat/...` prefix — no business-code changes. The compat layer is an adapter shim that reuses the existing transcription pipeline and task queue, fully isolated from the native `/v1` and `/v2`.

> Compat APIs are **off by default**; enable them explicitly at startup:
> ```bash
> # standard mode: offline + realtime (realtime also needs --enable-stream)
> python -m app.main --enable-openai-api --enable-dashscope-api --enable-stream --api-key sk-xxx
> # vLLM mode (--serve-mode vllm): streaming always on, realtime compat auto-mounts — no --enable-stream
> python -m app.main --serve-mode vllm --enable-openai-api --enable-dashscope-api --api-key sk-xxx
> ```

Compatibility endpoints retain the provider's response format. Use the native API to inspect configured capabilities and per-request warnings.

## Documentation map

The compat APIs are split by upstream ecosystem into two sub-documents:

| Sub-document | Contents |
|--------------|----------|
| [OpenAI Compatibility API](compat/openai_EN.md) | Transcription `POST /audio/transcriptions`, SSE streaming, translation (501), models, realtime `WS /realtime`, OpenAI error codes |
| [DashScope Compatibility API](compat/dashscope_EN.md) | Recorded-file recognition (submit / poll / second-hop), realtime `WS /inference` and `WS /realtime`, DashScope error codes |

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

Use `/realtime` for Qwen JSON events and Base64 PCM16, or `/inference` for Paraformer tasks and binary PCM. Both share authentication, session slots and the active streaming backend. Enable `--enable-dashscope-api` and, in standard and remote modes, `--enable-stream`.

The model query selects a protocol alias. Recognition uses the selected backend. Remote mode forwards audio to the configured upstream. See [Qwen configuration, turn handling and limits](compat/dashscope_EN.md#qwen-realtime).

## 2. Authentication

When the service is started with `--api-key`, all compat endpoints require `Authorization: Bearer <api-key>` (matching both SDKs' default behaviour). Realtime WS also accepts the query param `?token=<api-key>`. Without an api-key, requests pass through (not recommended in production).

## Capabilities & limits

| Capability | OpenAI compat | DashScope compat |
|------|------------|---------------|
| Offline transcription | ✅ transcriptions | ✅ recorded-file recognition |
| Local file upload | ✅ multipart | ❌ file_urls only (URLs) |
| Offline word timestamps | `verbose_json` + `word` returns available timings | `words[]` when available |
| Offline speaker diarization | No corresponding field | `diarization_enabled` when enabled on the server |
| Translation | ❌ 501 | ➖ n/a |
| HTTP streaming | ✅ stream=true (SSE) | ➖ n/a |
| Realtime whole-sentence | ✅ completed | ✅ Paraformer `result-generated` / Qwen `completed` |
| Realtime increments | ✅ delta (append-only suffixes) | ✅ Paraformer interim results / Qwen `text` + `stash` (server VAD) |
| Confidence/logprob | ➖ placeholder | ➖ not provided |
| Prompt/temperature/hotwords/disfluency | ❌ ignored | ❌ ignored |

> Enable the corresponding compatibility flag. Standard and remote modes also require `--enable-stream`. The `vad-offline` backend emits whole-sentence finals. Setting `--remote-stream-url` selects `remote-qwen-streaming`, which supports increments, as does `vllm-native` (streaming always enabled). Check `compat.realtime_protocols` and `compat.realtime_partial` for the active configuration. DashScope sends cumulative intermediate text. OpenAI emits delta suffixes for appends and skips revisions. The completed event carries the authoritative transcript.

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
- After the energy check, vLLM uses Silero and the incremental remote gateway uses FSMN to confirm speech. Speech events and partials start only after confirmation. The gateway also waits for confirmation before opening an upstream session. OpenAI and Qwen explicit commits of audio with no detected speech still receive an empty transcript.
- The OpenAI and Qwen adapters enable internal VAD events. Native `/v2/asr/stream` clients cannot enable them.

## Compat vs native v2

- Need to **integrate an existing OpenAI/DashScope ecosystem** (SDKs, off-the-shelf clients) → use the compat APIs.
- Need this service's **full feature set** (voiceprint DB, task list/cancel, unified realtime envelope, per-request parameter overrides) → use native [API v2](v2_EN.md).
- Very long audio: the OpenAI sync endpoint is bounded by `--openai-sync-timeout`; for very long clips prefer the DashScope async compat or native v2 async.

## Fields and degradation

| Endpoint | What the client receives | Transcription failure |
| --- | --- | --- |
| OpenAI HTTP | `verbose_json` with word granularity returns available `words[].word/start/end` in seconds. The language field prefers the request hint. No speaker labels. SSE streams text after decoding. | HTTP 500, `internal_error` |
| DashScope HTTP | Transcript sentences and words use milliseconds. `speaker_id` is an anonymous integer (A maps to 0). | Failed subtask, `InternalError` |
| OpenAI Realtime WS | Complete text in `completed`. With server VAD and incremental recognition, `delta` carries appended suffixes. No word times or speaker labels. | `conversation.item.input_audio_transcription.failed` for a committed item, `error` otherwise |
| DashScope Qwen WS `/realtime` | With server VAD and incremental recognition, combine `text` + `stash` for the preview. Use `completed.transcript` for the final text. No word times or speaker labels. | `conversation.item.input_audio_transcription.failed` for a committed item, `error` otherwise |
| DashScope Paraformer WS `/inference` | Cumulative partials for incremental modes. Final sentences may contain word times in milliseconds when `stream.word_timestamps` is available. No speaker labels. | `task-failed` |

If transcription fails for part of a file, OpenAI returns an error before sending text or starting SSE. DashScope marks the file as failed and omits its download link. Auxiliary failures alone still allow the transcript to be returned. Compatibility responses omit voiceprint identities, native `warnings` and the nonfatal `params_ignored` and `auxiliary_failed` notices. Punctuation stays in the text. Check [deployment capabilities](v2/basics_EN.md) before choosing an endpoint. For missing fields, use the native result for the same request options.

Set `ASR_API_KEY`, provide `speech.wav` and replace the example URL with a reachable copy. Poll the [DashScope task](compat/dashscope_EN.md#poll) for the transcript URL.

```bash
base=http://127.0.0.1:8765
curl -fsS "$base/v2/capabilities"
curl -fsS -H "Authorization: Bearer $ASR_API_KEY" \
  -F file=@speech.wav -F language=en -F with_words=true -F diarize=true \
  "$base/v2/asr/sync"
curl -fsS -H "Authorization: Bearer $ASR_API_KEY" \
  -F file=@speech.wav -F model=qwen3-asr-1.7b -F language=en \
  -F response_format=verbose_json -F 'timestamp_granularities[]=word' \
  "$base/compat/openai/v1/audio/transcriptions"
curl -fsS -H "Authorization: Bearer $ASR_API_KEY" \
  -H 'Content-Type: application/json' -H 'X-DashScope-Async: enable' \
  -d '{"model":"paraformer-v2","input":{"file_urls":["https://example.com/speech.wav"]},"parameters":{"language_hints":["en"],"diarization_enabled":true}}' \
  "$base/compat/dashscope/api/v1/services/audio/asr/transcription"
```
