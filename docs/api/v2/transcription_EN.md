# Transcription (v2)

[← API v2 overview](../v2_EN.md) ｜ [中文](transcription.md) | **English**

Use direct transcription for short clips or submit a task for long recordings to track progress and request cancellation. The caller selects the endpoint regardless of duration. Real-time transcription uses WebSocket and returns sentences as they finish.

## CPU gateway client examples

Start the remote gateway using the [deployment guide](../../deployment_EN.md). Run these examples at the repository root with Python 3.11+, httpx and websockets 15 or 16. The client uses only `ASR_API_KEY` for authentication. The default URL is `http://127.0.0.1:8765`. Use `--url` to change it or `--language en` for English.

```bash
python asr-service/examples/gateway.py sync short.wav
python asr-service/examples/gateway.py task long.wav
python asr-service/examples/gateway.py sentence short.wav
```

Sync prints the response directly. Task mode polls until completion and prints the result. Sentence mode streams a 16 kHz mono PCM16 WAV at real-time speed, sends `stop` and waits for `session.closed`. Expect one `final` per utterance. Incremental results require a separate streaming service and `remote_stream_url`, with one active session per instance. Remote realtime has no word timestamps or speaker labels. Explicit requests on the native protocol receive `params_ignored`. Check offline `warnings` for missing features.

## Table of Contents

- [Synchronous Transcription `POST /v2/asr/sync`](#synchronous-transcription)
- [Submit ASR Task `POST /v2/asr`](#submit-asr-task)
  - [Experimental offline options](#experimental-offline-options)
  - [Chinese ITN rules](#chinese-itn-rules)
  - [Language codes and normalization](#language-codes-and-normalization)
- [Audio Tagging `POST /v2/audio/tag`](#audio-tagging)
- [Real-time Transcription `WS /v2/asr/stream`](#real-time-transcription)
  - [Authentication](#authentication)
  - [Message Flow](#message-flow)
  - [Client → Server](#client--server)
  - [Server → Client](#server--client)
  - [Error Codes](#error-codes)
  - [WebSocket Close Codes](#websocket-close-codes)

---

## Synchronous Transcription

`POST /v2/asr/sync` is available only in v2. It shares the [task submission](#submit-asr-task) multipart form, authentication, upload limits and option validation. If authentication is enabled, add `-H "Authorization: Bearer $ASR_API_KEY"` to the following requests.

```bash
curl http://127.0.0.1:8765/v2/asr/sync \
  -F "file=@short.wav" -F "language=zh" -F "with_words=true"
```

The HTTP 200 body is the [`result` object from task detail](tasks_EN.md#result-structure). Read `full_text`, `segments` and optional `warnings` directly. The request bypasses the queue and produces no `task_id` or task history, even on failure.

| Status | Action |
|---|---|
| 400 / 401 / 413 | Check the audio format, duration and options (400), credentials (401) or upload size (413). |
| 422 | Supply the required file and check the types of form fields. |
| 500 | Local transcription failed. Check the service logs. |
| 502 | The upstream ASR request failed or returned an invalid response. Check the upstream service. |
| 503 | The service is starting or the offline inference slot is busy. Retry later or submit a task explicitly. |
| 504 | The wait for inference after upload exceeded 300 seconds by default. Adjust `--sync-timeout` or YAML `sync_timeout`. |

After a timeout or disconnect, the service requests cancellation and discards late results. The slot stays occupied until in-flight inference exits. The OpenAI-compatible `/compat/openai/v1/audio/transcriptions` endpoint still submits a task and waits, with its own `--openai-sync-timeout` and OpenAI response format. Use v2 for native options such as `diarize` and `scene_preset`.

## Submit ASR Task

```
POST /v2/asr
Content-Type: multipart/form-data
```

```bash
curl -X POST http://127.0.0.1:8765/v2/asr \
  -F "file=@/path/to/audio.mp3" \
  -F "language=zh"
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| file | File | Required | Audio file: WAV/MP3/FLAC/M4A/AAC/OGG/WMA/AMR/OPUS |
| language | string | null | Language hint; `null`/omitted = auto-detect. Accepted forms and normalization: see [below](#language-codes-and-normalization) |
| context | string | null | Experimental scene description, up to 512 characters |
| hotwords | repeated string | empty | Experimental terms, one per field. Up to 64 distinct terms of 64 characters each |
| with_itn | bool | false | Experimental Chinese inverse text normalization (ITN). Select Chinese explicitly, e.g. `language=zh` |
| identify_speakers | bool | false | Run voiceprint identification on the diarized speakers (requires both speaker diarization and the [voiceprint database](speakers_EN.md#speaker-diarization--voiceprint-identification) to be enabled) |
| return_speaker_id | bool | false | Return the voiceprint-DB uuid in `segments[].speaker_id` for matched/enrolled speakers (so clients can remember voiceprints; `result.speakers[]` always carries `speaker_id` — this flag only controls per-segment attachment) |
| with_punc | bool | server default | Restore missing sentence punctuation per chunk. Disabling restoration preserves punctuation already in the transcript. |
| with_words | bool | server default | Use valid backend word times, then try a loaded aligner for gaps. Disabling this skips both the timestamp request and alignment. |
| diarize | bool | server default | Whether to run speaker diarization (turn off to save compute; requires the speaker engine loaded) |
| max_segment | int | server default | VAD merge limit in seconds, range `[1, 30]`. An explicit value also splits long sentences at word boundaries when timing is available. A longer single word retains its full duration. |
| speaker_id_threshold | float | server default | Voiceprint 1:N identification threshold, range `[0, 1]`. Requires speaker identification and `identify_speakers=true`. |
| speaker_id_margin | float | server default | Voiceprint top1-top2 margin, range `[0, 1]`. Same requirements as the threshold. |
| scene_preset | string | server default | Scene preset `balanced`, `live` or `music`. Unknown names fall back to `balanced`. Requires audio tagging and scene detection. |

Omit `with_punc`, `with_words` or `diarize` to inherit the server default, or send `true` or `false` to request a specific setting. Voiceprint identification requires diarization. `return_speaker_id` and both voiceprint thresholds require `identify_speakers=true`. Out-of-range numbers return 400. Look for ignored options in `warnings` on direct responses or `result.warnings` on tasks.

#### Experimental offline options

Check [`GET /v2/capabilities`](basics_EN.md#choosing-capabilities-by-mode) first. Use any of the three options independently and treat missing entries as unavailable. Both native v2 offline endpoints and the v1 asynchronous endpoint share these fields. The [Python example](../../development_EN.md#offline-options-in-python) uses the same keywords and passes `hotwords` as a list of strings.

This synchronous request uses Qwen Transformers or offline vLLM with ITN enabled. Send a separate `hotwords` field for each term. To use recognition hints alone, omit `with_itn`. No ITN installation is needed for hints.

```bash
curl http://127.0.0.1:8765/v2/asr/sync -F "file=@call.wav" -F "language=zh" \
  -F "context=这是一段电力调度通话。" -F "hotwords=芦汀线" -F "hotwords=差动保护" -F "with_itn=true"
```

Start with a short scene description and add a few relevant names if needed. Both standard Qwen Transformers and offline vLLM pass the description to the model followed by a newline and space-separated terms. The server trims whitespace, skips empty entries and deduplicates terms in order. Commas within a term are preserved. The combined limit is 1,024 characters including separators. OpenVINO and remote ignore prompts. The gateway never forwards them upstream.

Both offline backends check for prompt echoes. The server retries only the affected chunk once without hints. Other chunks keep the original prompt.

- **Scene and combined prompt.** The server checks for a full echo of the scene description when it has at least 8 characters. If you also supply hotwords, the server checks for an echo of the entire prompt when the two parts total at least 8 characters. The count excludes whitespace and trailing periods, question marks and exclamation marks from each part.
- **Hotwords.** For lists of two or more terms, the server checks for an echo of the entire list regardless of character count. For short audio chunks, it also checks for long runs of consecutive terms copied in order from most of the list.

**For short commands, start with the term the model is likely to mishear.** For “差动保护动作”, try just `hotwords=差动保护`. Supplying both “差动保护” and “动作” can trigger an unprompted retry that substitutes a similar-sounding word.

When two or three terms form a short command, the server keeps the retry text and its word timings if both passes agree and the unprompted retry has no spaces between the terms. A repeated scene or combined prompt that meets the length threshold still counts as an echo, as does a full space-separated list of two or more terms. If the retry fails, returns no text or still echoes the prompt, the server marks that chunk as `[识别失败]` and preserves successful chunks. If all speech chunks fail, transcription fails.

#### Chinese ITN rules

After [enabling ITN](../../deployment_EN.md#optional-chinese-itn-experimental), you can use this request on OpenVINO and remote gateways as well. Replace `call.wav` with a recording in Chinese. Select Chinese explicitly even if the recognizer can detect it.

```bash
curl http://127.0.0.1:8765/v2/asr/sync \
  -F "file=@call.wav" -F "language=zh" -F "with_itn=true"
```

Here is an excerpt from a synchronous response. For an asynchronous task, read the same fields under `result` in the [task details](tasks_EN.md#result-structure).

```json
{
  "full_text": "今天增长了百分之十二点五。",
  "segments": [
    {
      "text": "今天增长了百分之十二点五。",
      "display_text": "今天增长了12.5%。"
    }
  ]
}
```

**`full_text` and `segments[].text` always contain the original transcript.** Only changed segments include `display_text`. Use `text` for the others. Word timings still refer to the original. The rules require unambiguous wording and clear boundaries.

| Type | Condition | Original | Normalized |
| --- | --- | --- | --- |
| Date | Complete, valid year, month and day | 二零二六年十二月三十一日。 | 2026/12/31。 |
| Percentage | “百分之” followed by a clear number | 百分之十二点五。 | 12.5%。 |
| Verification code | 4 or 6 digits, including leading zeros | 验证码是零一二三。 | 验证码是0123。 |
| Order number | 8 digits, including leading zeros | 订单号是零一二三四五六七。 | 订单号是01234567。 |
| Amount per person | “每人” followed by an unambiguous integer from 10 to 999 and “元” or “块钱” | 每人一百五十元。 | 每人150元。 |

For identifiers, “验证码”, “订单号” or “订单编号” must be followed immediately by “是”, “为” or a full-width colon and then by Chinese digits spoken one at a time. “每人一百五元” is ambiguous and “共一百五十元” lacks “每人”, so both stay unchanged. ITN keeps segments separate. If “百分之九十” is followed by “五请记录” in the next segment, the first segment stays unchanged because the number may continue.

`warnings` lists unsupported options and hints removed during an echo retry. With speech present, ITN requests warn with `with_itn` if Chinese was not explicitly selected, ITN is unavailable or processing fails. Silence or a lack of rule matches alone does not trigger an ITN warning. Real-time WebSocket, OpenAI and DashScope endpoints do not offer these three options.

#### Per-chunk completion and warnings

All [four offline entry points](../../development_EN.md#call-the-offline-pipeline-from-python) use these rules.

1. Keep complete punctuation such as `到了！` and `“Wait.”`. A decimal point in `3.14` does not end a sentence. Only speech chunks missing an ending use the loaded restorer. If native punctuation cannot be disabled, the text retains it and `warnings` includes `with_punc`.
2. After restoration, check word order, text coverage, monotonic times and chunk bounds. Valid word times need no language. For local alignment, use a valid structured `language`, then a Qwen prefix, then the request hint. Skip alignment for unknown or unsupported languages. Validate again after splitting sentences and keep valid words elsewhere.
3. If a requested or attempted step fails, use the transcript, read the deduplicated `warnings` and check each segment for `words` and `speaker`. Silence, disabled optional output and successful repairs do not trigger those warnings. A failed remote transcription returns HTTP 502 on native sync or `failed` on a queued job.

In offline results a single aligned word can include punctuation or a math symbol, as in `1,500`, `src/main.py` or `mode=fast`. When the aligner omits internal separators, the service restores the matching span of the transcript without changing the word times. It cannot skip missing letters, digits or whitespace to join unrelated words. See [word timing and segment boundaries](../../architecture_EN.md#why-model-chunks-and-subtitle-lines-differ).

For a text-only upstream with `--remote-enable-align`, add `language=en` to the example request above. Without a detected language, hint or valid upstream word times, `with_words=true` returns the text with a `with_words` warning. See the [capability matrix](basics_EN.md#choosing-capabilities-by-mode).

#### Language codes and normalization

`language` accepts three forms, normalized server-side to the engine's language name before inference:

- **Language codes**: `zh` / `en` / `yue` / `ja` …
- **Canonical English names** (case-insensitive): `Chinese` / `English` / …
- **With region subtags**: `zh-CN` / `en_US` (resolved by primary subtag)

The multipart API for remote offline and whole-utterance streaming cannot forward `yue` or `Cantonese`. These requests use automatic detection. Offline results list `language` in `warnings` and report only the language detected upstream. Streaming sessions send a nonfatal `params_ignored` notice. Incremental remote sessions always use automatic detection.

`zh`, `Zh`, `zh-CN` and `Chinese` all normalize to `Chinese`. Unknown values leave the language unspecified. Auto-detection depends on the backend. Native offline forms and [Python calls](../../development_EN.md#call-the-offline-pipeline-from-python) share this rule.

Supported languages (30): `Chinese`, `English`, `Cantonese`, `Arabic`, `German`, `French`, `Spanish`, `Portuguese`, `Indonesian`, `Italian`, `Korean`, `Russian`, `Thai`, `Vietnamese`, `Japanese`, `Turkish`, `Hindi`, `Malay`, `Dutch`, `Swedish`, `Danish`, `Finnish`, `Polish`, `Czech`, `Filipino`, `Persian`, `Greek`, `Romanian`, `Hungarian`, `Macedonian`.

Task submission response:

```json
{"task_id": "550e8400-e29b-41d4-a716-446655440000"}
```

A successful submission returns only the `task_id`; **the recognition result is retrieved by polling the task-management endpoints** — see [Task Management · Get Task Detail](tasks_EN.md#get-task-detail) for detail queries and the result structure (`segments` / `words` / speaker fields).

**Limits**: max file size 1GB, audio duration 1s to 4 hours.

| Status Code | Meaning |
|-------------|---------|
| 200 | Submitted, returns `task_id` |
| 400 | Unsupported audio format or out-of-range option |
| 401 | Authentication failed |
| 413 | File too large (>1GB) |
| 503 | Service not ready / task queue full |

## Audio Tagging

```
POST /v2/audio/tag
Content-Type: multipart/form-data
```

Tagging only — detects audio events and the scene timeline without transcribing speech. Requires audio tagging to be enabled on the server (`--enable-audio-tagging`).

For an all-zero PCM recording, `audio_events` is empty. With `with_scene=true` the timeline covers the recording as `silence`. Quiet, nonzero windows still go through the tagger. Event and scene times are in milliseconds.

```bash
curl -X POST http://127.0.0.1:8765/v2/audio/tag \
  -F "file=@/path/to/audio.mp3" \
  -F "with_scene=true"
```

**Authentication**: when an API key is configured, a Bearer Token is required (otherwise `401`); open when no `api_key` is set.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| file | File | Required | Audio file: same formats as [`POST /v2/asr`](#submit-asr-task) |
| with_scene | bool | true | Whether to return the scene timeline |
| scene_preset | string | (server default) | Per-request scene preset override: `balanced` / `live` / `music` |

> Note: this endpoint has no transcript, so **lyrics-aware singing recovery does not apply** (see [Configuration · Audio Tagging](../../configuration_EN.md#audio-tagging-general-audio-event-tagging--derived-scene)); accompanied singing may read as `music` — for per-sentence scenes use `/v2/asr`.

Response (200):

```json
{
  "audio_events": [{"label": "Speech", "start_ms": 0, "end_ms": 2000, "confidence": 0.9}],
  "scene_timeline": [{"label": "speech", "start_ms": 0, "end_ms": 2000,
                      "scene_scores": {"speech": 0.62, "music": 0.18, "singing": 0.03}}]
}
```

- `audio_events`: onset/offset-aggregated event segments (see [Result Structure](tasks_EN.md#result-structure) for the field semantics).
- `scene_timeline`: run-length-merged contiguous scene segments, each with `scene_scores` (per-bucket distribution); omitted / `null` when `with_scene=false`.

| Status Code | Meaning |
|-------------|---------|
| 200 | Tagging result returned |
| 400 | Unsupported audio format |
| 401 | Authentication failed |
| 413 | File exceeds the 1 GiB upload limit |
| 503 | Audio tagging is not enabled on the server |

## Real-time Transcription

```
WS /v2/asr/stream
```

**Prerequisites**: vLLM always mounts this endpoint. In standard and remote modes, enable realtime (`--enable-stream` or config `enable_stream: true`). The endpoint does not exist otherwise; probe [`GET /v2/capabilities`](basics_EN.md#capabilities) and check `stream.enabled` first.

> Browser test page: start with `--web` and open `/web-ui/stream` (microphone capture / simulated streaming from an audio file).

### Authentication

When an API key is configured, the connection must carry one of the following (otherwise rejected with close code `1008`):

- Query parameter: `ws://host:port/v2/asr/stream?token=sk-your-key`
- Header: `Authorization: Bearer sk-your-key` (browser WebSocket API does not support custom headers — use the query parameter there)

### Message Flow

```
Client                                  Server
  │ ──── WebSocket connect ─────────────▶ │
  │ ◀─── {"type":"session.created",...} ─ │   protocol/backend/capabilities announced on connect
  │ ──── {"type":"start",...} ──────────▶ │   session configuration
  │ ──── binary audio frames × N ───────▶ │   PCM16 little-endian, mono
  │ ◀─── {"type":"final",...} (per seg) ─ │   sentence-level results after VAD segmentation
  │ ──── {"type":"stop"} ───────────────▶ │   end of stream
  │ ◀─── {"type":"final",...} (flush) ─── │
  │ ◀─── {"type":"session.closed",...} ── │
  │ ◀──── WebSocket normal close ──────── │
```

### Client → Server

**`start` (first message, JSON text frame)**:

```json
{"type": "start", "audio_fs": 16000, "language": null, "wav_name": "stream"}
```

| Field | Default | Description |
|-------|---------|-------------|
| audio_fs | 16000 | Sample rate, 8000–96000 allowed; non-16k input is resampled server-side |
| language | null | Language hint; `null`/omitted = auto-detect. Same accepted forms and normalization as [offline submit](#language-codes-and-normalization) (invalid/unrecognized codes fall back to auto-detect, no error) |
| wav_name | "stream" | Session name (for display) |
| identify_speakers | false | Run voiceprint identification on speaker labels (requires `session.created.capabilities.speaker_identification=true`). This field and `return_speaker_id` accept only JSON booleans. Strings, numbers and `null` trigger `invalid_config`. |
| return_speaker_id | false | Return the voiceprint-DB uuid in `final.speaker_id` for matched/enrolled speakers (so clients can remember voiceprints); requires `identify_speakers=true`, otherwise ignored |
| noise_filter | server default | Requires `capabilities.noise_filter_tunable=true`. Omit to inherit the server setting, send `true` to enable segment gating or `false` to disable it. When disabled, energy and SNR overrides appear in `params_ignored`. |
| energy_floor_dbfs | server default | Override the absolute energy gate (dBFS) for this session, range `[-90, 0]`; out-of-range returns `invalid_config` |
| snr_min_db | server default | Override the adaptive SNR gate (dB) for this session, range `[0, 40]`; `0` disables this gate |
| speaker_threshold | server default | Online clustering cosine threshold in `[0.2, 0.9]`. When diarization is inactive, this and the next two clustering overrides appear in `params_ignored`. |
| speaker_min_seg_ms | server default | Short-segment threshold in ms, range `[0, 10000]`. Shorter segments can only match existing speakers. An unmatched segment has no label and does not trigger a processing error. |
| speaker_max | server default | Max speakers, range `[1, 50]` |
| speaker_id_threshold | server default | Voiceprint identification threshold, range `[0, 1]`. Requires speaker identification support, diarization and `identify_speakers=true`. |
| speaker_id_margin | server default | Voiceprint top1-top2 margin, range `[0, 1]`. Same requirements as the threshold. Inactive parameters appear in `params_ignored`. |
| max_end_silence_ms | server default | Trailing silence in milliseconds, 200–2000. Available when `stream.endpoint_tunable=true`. Incremental backends ignore this native override. |
| max_segment_sec | server default | Long-sentence fallback split (seconds), range `[1, 60]` |
| chunk_size_sec | engine default | Decoding chunk duration in seconds, 0.5–5 inclusive. Accepts numbers and numeric strings such as `"1.0"`. Booleans are invalid. Requires `stream.chunk_size_tunable=true` (local vLLM). This setting does not change the client audio frame size. |
| scene_preset | server default | With `stream.scene_preset_tunable=true`, select `balanced`, `live` or `music` for this session. Unknown names fall back to `balanced`. |
| with_punc / with_words / diarize | server default | Check `stream.features`. Whole-utterance modes can skip local restoration. Only standard supports loaded word times and speaker labels per session. |

> **Validation and notices** These overrides apply only to this session. Check `session.created.capabilities` first. An unsupported chunk duration or scene preset triggers nonfatal `params_ignored`. Invalid types or values outside the supported range trigger fatal `invalid_config`.
> A well-formed param whose feature isn't enabled (e.g. `diarize:true` with no speaker engine loaded) does NOT error —
> the server sends a non-fatal `error` after `start` (`code="params_ignored"`, `fatal=false`) whose `message` lists the ignored params.
> The VAD sensitivity `vad_speech_noise_thres` is a server-global setting (FunASR constraint) and cannot be adjusted per session.

**Audio frames (binary frames)**: PCM16 little-endian, mono, at the declared `audio_fs`. Max 2MB per frame (oversized frames are rejected without disconnecting).

**`stop` (JSON text frame)**: `{"type": "stop"}` — the server flushes the last segment, sends `session.closed`, and closes normally.

**`enroll` (JSON text frame, optional)**: explicitly enroll a speaker cluster into the voiceprint DB mid-session so the client gets a stable uuid.

```json
{"type": "enroll", "label": "B", "name": "Zhang San", "consent": true}
```

| Field | Description |
|-------|-------------|
| label | In-session anonymous label (the A/B/C… of `final.speaker`), max 32 chars |
| name | Display name to enroll, max 128 chars |
| consent | Must be `true` (voiceprint is biometric data); otherwise returns `enroll_failed` |

> Requires `capabilities.speaker_identification=true` and diarization enabled for this session. The server enrolls the label's current centroid as a single template and returns `speaker_id` in `enroll.ack`. When `identify_speakers` is off, duplicate checks use the server's default threshold and margin. Names and IDs in subsequent `final` events still depend on the identification and ID return settings.
> Quality gate: the label's accumulated effective speech must be ≥ `speaker_enroll_min_sec` (default 3s, same as offline manual enrollment); otherwise it returns `enroll_failed` — let the speaker talk a bit more and retry.
> Dedup: if the label's centroid already matches an existing speaker, the server **adds a template and reuses that `speaker_id`** (no duplicate row; a placeholder name `说话人_NN` is renamed to this `name`), and `enroll.ack.matched_existing=true`.
> Any failure returns a non-fatal `error` (`code="enroll_failed"`, no disconnect). The server can also auto-enroll unmatched clusters via `stream_speaker_auto_enroll` (off by default).

### Server → Client

All server-to-client messages use a uniform envelope and carry a `type`:

| type | Fields | Description |
|------|--------|-------------|
| `session.created` | `protocol`("qwen3-asr-stream") / `protocol_version`("1.0") / `mode` / `backend` / `sample_rate` / `capabilities` / `limits` | Sent on connect; `capabilities` contains `features` / `partial_results` / `word_timestamps` / `languages_auto` / `language_hint` / `speaker_labels` / `speaker_identification`, plus tunability flags `noise_filter_tunable` / `speaker_tunable` / `endpoint_tunable` / `chunk_size_tunable` / `scene_preset_tunable` / `output_toggles` (whether the corresponding overrides can be tuned in this session); `limits` contains `max_frame_bytes` / `max_backlog_bytes` — clients pushing faster than real time should pace themselves accordingly (use `final.end` as processing-progress feedback and keep the unprocessed backlog below the limit) |
| `partial` | `seg_id` / `text` | Intermediate result (only for backends with `partial_results=true`; vad-offline does not produce them) |
| `final` | `seg_id` / `text` / `start` / `end` / `words` / `speaker` / `speaker_name` / `speaker_id` / `scene` / `scene_scores` | Finalized sentence-level result; `start`/`end` in milliseconds; `words` only when `word_timestamps=true`; `speaker` (anonymous label A/B/C…) only when `speaker_labels=true` and this segment is decidable; `speaker_name` only when `identify_speakers=true` and a voiceprint matches; `speaker_id` (voiceprint-DB uuid) only when `return_speaker_id=true` and matched/enrolled; `scene` (segment's dominant scene) / `scene_scores` (per-bucket distribution) only when `capabilities.stream.scene=true`, semantics identical to offline `segments[].scene` / `scene_scores` |
| `enroll.ack` | `label` / `speaker_id` / `name` / `matched_existing` | Acknowledgement of a successful explicit `enroll`: `speaker_id` is the speaker's uuid, `name` the final display name; `matched_existing=true` means it matched an existing speaker and appended a template (no new row) |
| `scene` | `label` / `confidence` / `since` / `scores` | Current scene update (only when `capabilities.stream.scene=true`); `label` is the current scene; `since` is the start timestamp in milliseconds; `scores` holds per-content-bucket representative scores. Emitted only on a state **change** (hysteresis-smoothed; a continuous state is emitted once) — for per-sentence scene use `final.scene` |
| `error` | `code` / `message` / `seg_id` / `fatal` | The session terminates when `fatal=true` |
| `session.closed` | `reason` | Session ended |

vLLM now converts cumulative sample counts to milliseconds. Ten 100.5 ms packets end at 1005 ms. Earlier versions rounded each packet down and reported 1000 ms. Field types and units are unchanged.

The `remote-qwen-streaming` backend detects pauses in windows of up to 20 ms within each packet. A single packet can end one utterance and start another. The gateway buffers the latest half second while its existing FSMN model checks for speech. Once confirmed, it includes up to 200 ms before the detected onset. The gateway attenuates loud input only for detection and preserves the original volume upstream.

Unconfirmed segments consume no segment ID, open no upstream session and produce no `partial` or `final`. The audio clock keeps advancing during detection. Confirmation can delay the first partial and may miss very short or masked speech.

`final` example:

```json
{"type": "final", "seg_id": 0, "text": "甚至出现交易几乎停滞的情况。", "start": 320, "end": 3520}
```

`scene` example:

```json
{"type": "scene", "label": "speech", "confidence": 0.86, "since": 1000, "scores": {"speech": 0.86, "singing": 0.0, "music": 0.04}}
```

### Error Codes

Values of `code` in the uniform `error` envelope:

| code | fatal | Description |
|------|-------|-------------|
| `params_ignored` | no | Unsupported option, typically after `start`. Upstream punctuation may become known only at the end of the utterance. |
| `auxiliary_failed` | no | `message` lists failed steps. An utterance warning carries the `seg_id` of the single following `final`. Continue receiving without replaying audio. |
| `invalid_config` | yes | `start` message validation failed (e.g. `audio_fs` out of range) |
| `frame_too_large` | no | Frame exceeds 2MB; the frame is dropped |
| `backlog_overflow` | yes | Processing backlog exceeds 8MB (~4 minutes of audio); session disconnected |
| `feed_failed` | no | A segment failed to process; skipped, session continues |
| `enroll_failed` | no | An `enroll` message failed (malformed / missing consent / unknown label / insufficient sample duration / feature not enabled / DB error); no disconnect |
| `session_timeout` | yes | Session exceeded the max duration (default 1 hour) |
| `internal` | yes | Includes failed transcription. No successful `final` for that utterance. |

For example, a missing word alignment leaves the transcript available. `final.start/end` use milliseconds. `final.words[].start/end` use seconds from session start.

```json
{"type":"error","code":"auxiliary_failed","message":"辅助处理未完成: with_words","seg_id":0,"fatal":false}
```

### WebSocket Close Codes

| Close Code | Description |
|------------|-------------|
| 1000 | Normal completion (stop flow finished) |
| 1008 | Authentication failed |
| 1011 | Service not ready / fatal internal error |
| 1013 | Concurrent session limit reached (default 16, tunable via `max_stream_sessions`) |
