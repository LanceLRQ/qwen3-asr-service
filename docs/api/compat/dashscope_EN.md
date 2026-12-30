# DashScope Compatibility API

[← Compatibility APIs Overview](../compat_EN.md) ｜ [中文](dashscope.md) | **English**

Use Paraformer for async file recognition and `WS /inference`. Qwen realtime uses `WS /realtime`. Both protocols run on this service. Enable `--enable-dashscope-api`. Standard and remote modes also need `--enable-stream` for WebSockets. See [authentication and base URLs](../compat_EN.md#2-authentication).

For offline recognition use `dashscope.base_http_api_url = "http://<host>:8765/compat/dashscope/api/v1"`. This API takes `file_urls`. For multipart uploads use [OpenAI](openai_EN.md#transcription) or [native v2](../v2/transcription_EN.md).

## Table of Contents

- [Submit (async)](#submit-async)
- [Poll](#poll)
- [Second-hop transcript](#second-hop-transcript)
- [Realtime `WS /inference`](#realtime)
- [Qwen `WS /realtime`](#qwen-realtime)
- [Error codes](#error-codes)

---

## Submit (async)

`POST /services/audio/asr/transcription`, header `X-DashScope-Async: enable` (required; missing → 400).

```json
{ "model":"paraformer-v2",
  "input":{"file_urls":["https://example.com/a.wav"]},
  "parameters":{"language_hints":["zh"],"diarization_enabled":false} }
```

| Param | Supported | Mapping |
|------|------|------|
| `input.file_urls[]` | ✅ | Server-side download (SSRF-guarded); one subtask per URL; ≤16 per request |
| `parameters.language_hints[0]` | ✅ | → recognition language |
| `parameters.diarization_enabled` | ✅ | → speaker diarization |
| `parameters.speaker_count` | ❌ ignored | Max speakers is a service-level setting (`--speaker-max`), not per-request |
| `parameters.channel_id` | ❌ | Mono, fixed channel 0 |
| `disfluency_removal_enabled` / `special_word_filter` / `timestamp_alignment_enabled` | ❌ ignored | No corresponding capability |

> ⚠️ `file_urls` must be **reachable** by this service; private/loopback addresses are blocked by default (SSRF guard), overridable with `--compat-fetch-allow-private` (trusted intranet only).

Response: `{"output":{"task_status":"PENDING","task_id":"<id>"},"request_id":"<rid>"}`

## Poll

`POST|GET /tasks/{task_id}`:

```json
{ "output":{"task_id":"<id>","task_status":"SUCCEEDED",
    "results":[{"file_url":"https://…/a.wav",
                "transcription_url":".../tasks/<id>/transcription/0",
                "subtask_status":"SUCCEEDED"}],
    "task_metrics":{"TOTAL":1,"SUCCEEDED":1,"FAILED":0}} }
```
Poll with GET or POST. Files being downloaded or queued are `PENDING`. Files being processed are `RUNNING`. Once all files finish, the parent reports `SUCCEEDED` if any file succeeded and `FAILED` if all files failed. Check each `results[].subtask_status` and follow `transcription_url` only for successful files.

- Download and submission failures affect only the file that failed. It reports `FAILED` with a `null` URL. URL parsing errors return `FetchForbidden`, a full queue returns `Throttling`, and unexpected errors return `InternalError`.
- If transcription fails for part of a file, that file reports `FAILED` with `InternalError` and a `null` URL. Accessing its transcript directly returns HTTP 500. Missing auxiliary results such as word times or speaker labels still allow the text to be downloaded.
- Polling refreshes the parent record. A completed file may expire sooner. It then reports `FAILED` with `UNKNOWN_TASK` and its previous URL returns HTTP 404. Other successful files remain available.

> Behind a reverse proxy / in containers, set `--compat-external-base-url` for the `transcription_url` external base; otherwise it is derived from `X-Forwarded-Proto/Host` or the request address.
> The parent registry lives in memory. After the parent expires or the service restarts, polling returns HTTP 404 with `UNKNOWN_TASK`. Resubmit the task.

## Second-hop transcript

`GET /tasks/{task_id}/transcription/{idx}`, time unit **milliseconds**:

```json
{ "file_url":"https://…/a.wav",
  "transcripts":[{"channel_id":0,"content_duration_in_milliseconds":8470,"text":"full transcript",
    "sentences":[{"begin_time":0,"end_time":3200,"text":"…","sentence_id":1,"speaker_id":0,
                  "words":[{"begin_time":0,"end_time":200,"text":"hi","punctuation":""}]}]}] }
```

**Example**:
```python
import dashscope
dashscope.base_http_api_url = "http://localhost:8765/compat/dashscope/api/v1"
dashscope.api_key = "sk-xxx"
from dashscope.audio.asr import Transcription
task = Transcription.async_call(model="paraformer-v2",
        file_urls=["https://example.com/a.wav"], language_hints=["zh"])
result = Transcription.wait(task=task.output.task_id)   # SDK polls + fetches transcription_url
print(result.output)
```

## Realtime

```
WS /inference
```

Paraformer realtime (standard and remote modes need `--enable-stream`; under vLLM mode `--serve-mode vllm` it auto-mounts with `--enable-dashscope-api`, no `--enable-stream` needed). ws base = `ws://<host>:8765/compat/dashscope/api-ws/v1`. `header/payload` envelope:

1. Client → `run-task`: `{"header":{"action":"run-task","task_id":"<uuid>","streaming":"duplex"},"payload":{"parameters":{"format":"pcm","sample_rate":16000,"language_hints":["zh"]}}}`
2. Server → `task-started`
3. Client → binary PCM frames (~100ms each)
4. Server → per sentence `result-generated`: `payload.output.sentence` with `sentence_id`/`begin_time`/`end_time`(ms)/`text`/`sentence_end:true`/`words[]`. `sentence_id` starts at 1 per task and increments after each final; intermediate and final results for the same sentence share an ID. A new task on a reused connection resets the sequence to 1.
5. Client → `finish-task` → Server → `task-finished`
6. The same connection can issue another `run-task`. Each task reads its own `language_hints`. Omit the field or send an empty array for automatic detection.

> **Capabilities & limits**  Standard and remote whole-utterance sessions emit `result-generated` with `sentence_end=true`. Native vLLM and incremental remote sessions also emit cumulative text with `sentence_end=false`, null begin/end times and no `words`. Incremental remote requires a separate `--remote-stream-url` service and supports a single session.

---

## Qwen Realtime

```text
ws://<host>:8765/compat/dashscope/api-ws/v1/realtime?model=qwen3-asr-flash-realtime
```

Recognition uses the configured backend. Remote mode sends audio to the selected upstream. The default alias above also accepts the snapshot suffixes `-2025-10-27` and `-2026-02-10`. Other names return `invalid_model` and close with code 1008. With the DashScope Python SDK, pass the URL without the query string and the alias separately as `model`.

After `session.created`, you can update the session before streaming. Omitted fields keep their values. Supply a valid language string or omit `language` at the start for automatic detection. A manual turn looks like this.

```json
{"event_id":"c1","type":"session.update","session":{"input_audio_format":"pcm","sample_rate":16000,"input_audio_transcription":{"language":"zh"},"turn_detection":null}}
```

- Wait for `session.updated`. Send `input_audio_buffer.append` with Base64 audio in `audio`. Use mono signed 16-bit little-endian PCM (`pcm` or `pcm16`) at 16000 Hz (default) or 8000 Hz. Opus is unsupported. The decoded frame limit defaults to 2 MiB. Invalid or oversized frames return `invalid_value` or `frame_too_large` and leave queued audio intact.
- **Manual** (`turn_detection: null`). Each `input_audio_buffer.commit` with pending audio produces one `input_audio_buffer.committed`, one `conversation.item.created` and one `conversation.item.input_audio_transcription.completed`. Internal splits are combined. Committed silence gives an empty transcript. An empty commit returns `input_audio_buffer_commit_empty`.
- **Automatic** (default). Set `turn_detection` to `{"type":"server_vad","silence_duration_ms":400}` to adjust trailing silence (200–2000 ms). Speech start and stop precede automatic commitment. Manual commits with pending audio return `invalid_value` in this mode. vLLM and incremental remote sessions can also send `conversation.item.input_audio_transcription.text`. Replace the preview with `text + stash` each time. The final `transcript` is authoritative.
- Match `item_id` to `item.id` in the creation event. `previous_item_id` points to the preceding item. Finish with `session.finish`. Pending speech completes before `session.finished`, followed by a normal close. With no speech left, the server only sends `session.finished`. An inference failure after commitment emits `…failed` and closes with code 1011.
- After an automatic turn, use `session.update` to switch to manual mode even if the client keeps sending all-zero PCM frames. This silence counts toward the timeline and is excluded from the next commit.
- If speech is pending or manual audio is uncommitted, the server returns `invalid_config` and keeps the audio. To preserve short utterances, whole-utterance mode treats nonzero buffered samples as pending, so microphone noise can also block an update. vLLM retains up to half a second of audio while confirming speech. Incremental remote sessions block updates during an active utterance even before the first partial.
- Invalid configuration at a turn boundary closes with code 1008. The local backend uses its own VAD threshold and prefix padding. No emotion labels are generated.
- Omitting the language in a session update preserves the effective hint. Remote whole-utterance sessions switch to automatic detection for `yue` or `Cantonese`. Remote incremental sessions always use automatic detection. In both cases `session.updated` returns an empty `input_audio_transcription` object, transcription events omit `language`, and the gateway still applies the requested trailing silence.

Protocol references cover the [client events](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-client-events) and [server events](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-server-events). The local limits above apply.

---

## Error codes

DashScope style `{"code","message","request_id"}`:

| HTTP | code | Scenario |
|------|------|------|
| 400 | `InvalidParameter` | missing X-DashScope-Async, empty/>16 file_urls |
| 401 | `InvalidApiKey` | auth failure |
| 404 | `UNKNOWN_TASK` | task_id missing/expired/lost after restart |
| subtask | `FAILED` + code | download failure/SSRF reject/transcription failure/queue busy (`Throttling`) (in `results[].subtask_status`) |

> For local file upload / HTTP streaming see [OpenAI Compatibility API](openai_EN.md); for compat-vs-native tradeoffs see the [Compatibility APIs Overview](../compat_EN.md#compat-vs-native-v2).
