# Task Management (v2)

[← API v2 overview](../v2_EN.md) ｜ [中文](tasks.md) | **English**

After [`POST /v2/asr`](transcription_EN.md#submit-asr-task), use the returned ID to track progress, read results or request cancellation. [`POST /v2/asr/sync`](transcription_EN.md#synchronous-transcription) and Python `service.transcribe` return the [transcription result](#result-structure) directly without creating a task. See the [Python task example](../../development_EN.md#call-the-offline-pipeline-from-python).

This long-recording example uses `jq` to extract the ID. If authentication is enabled, add `-H "Authorization: Bearer $ASR_API_KEY"` to each command.

```bash
base=http://127.0.0.1:8765/v2
task_id=$(curl -fsS "$base/asr" -F file=@meeting.wav -F language=zh -F diarize=true | jq -er .task_id)
curl -fsS "$base/tasks/$task_id"  # Poll and read result once completed.
```

## Table of Contents

- [List Tasks `GET /v2/tasks`](#list-tasks)
  - [Pagination and search](#pagination-and-search)
- [Get Task Detail `GET /v2/tasks/{task_id}`](#get-task-detail)
  - [Result Structure](#result-structure)
- [Cancel / Delete Task `DELETE /v2/tasks/{task_id}`](#cancel--delete-task)
- [How Task Persistence Affects the API](#how-task-persistence-affects-the-api)

---

## List Tasks

```
GET /v2/tasks
```

```bash
# All active tasks
curl http://127.0.0.1:8765/v2/tasks

# Filter by status
curl http://127.0.0.1:8765/v2/tasks?status=processing

# Include historical tasks (requires task persistence: enable_task_store)
curl "http://127.0.0.1:8765/v2/tasks?history=true&limit=20"
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| status | string | null | Filter: `pending` / `processing` / `completed` / `failed` / `cancelled` |
| history | bool | false | Merge historical tasks from the persistence store (no effect when `enable_task_store` is off) |
| limit | int | 50 | Ordinary queries apply this only with `history=true` and persistence enabled. Paged queries always apply it |

Response (sorted by creation time, descending; results not included):

```json
{
  "total": 2,
  "tasks": [
    {
      "task_id": "550e8400-...",
      "status": "completed",
      "progress": 1.0,
      "language": null,
      "wav_name": "meeting.mp3",
      "created_at": "2026-06-04T10:30:00",
      "finished_at": "2026-06-04T10:31:00",
      "error": null
    },
    {
      "task_id": "660e8400-...",
      "status": "processing",
      "progress": 0.45,
      "language": "zh",
      "wav_name": "interview.wav",
      "created_at": "2026-06-04T10:31:00",
      "finished_at": null,
      "error": null
    }
  ]
}
```

### Pagination and search

Check for `task_history.paged=true` in [capabilities](basics_EN.md#capabilities). Requesting `paged=true` or supplying either `cursor` or `filename` enables pagination. Other requests retain the response and `limit` behavior above.

```bash
base=http://127.0.0.1:8765/v2
page=$(curl -fsSG "$base/tasks" -d history=true -d paged=true -d limit=50 \
  -d status=completed --data-urlencode 'filename=meeting')
printf '%s\n' "$page"
cursor=$(printf '%s' "$page" | jq -r '.next_cursor // empty')
if [ -n "$cursor" ]; then
  curl -fsSG "$base/tasks" -d history=true -d paged=true -d limit=50 \
    -d status=completed --data-urlencode 'filename=meeting' --data-urlencode "cursor=$cursor"
fi
```

- `history=true` merges memory and stored records. The in-memory version wins for duplicate IDs. With persistence disabled, pagination still covers in-memory tasks. The service filters by status and name before sorting by `created_at`, then `task_id`, both descending. `filename` matches a literal substring of `wav_name` with Unicode case folding. It treats `%` and `_` literally.
- `total` counts items on this page. Pass the opaque `next_cursor` string unchanged as the URL-encoded `cursor` on the next request. A value of `null` marks the last page. Start over when changing filters.
- Each task adds `can_delete`. It is `true` only for a terminal record with a completion time that exists solely in the persistent store. The service checks again at deletion.
- **Only paged queries** require `limit` between 1 and 500 inclusive. An invalid limit or cursor returns `422`. A history store read failure returns `503`. Retry later.

## Get Task Detail

```
GET /v2/tasks/{task_id}
```

Response (completed):

```json
{
  "task_id": "550e8400-...",
  "status": "completed",
  "progress": 1.0,
  "result": {
    "segments": [
      {
        "start": 0.0,
        "end": 3.2,
        "text": "甚至出现交易几乎停滞的情况。",
        "words": [
          {"text": "甚", "start": 0.0, "end": 0.15},
          {"text": "至", "start": 0.15, "end": 0.30}
        ]
      }
    ],
    "full_text": "甚至出现交易几乎停滞的情况。",
    "language": null,
    "align_enabled": true,
    "punc_enabled": true
  },
  "error": null,
  "wav_name": "meeting.mp3",
  "created_at": "2026-06-04T10:30:00",
  "finished_at": "2026-06-04T10:31:00"
}
```

- Task status flow: `pending` → `processing` → `completed` / `failed` / `cancelled`.
- For unknown tasks, the endpoint returns 200 with `status` set to `not_found`.
- If the task is absent from memory and the history store is temporarily unavailable, the endpoint returns `503`. Keep the task ID and retry the same GET request later to avoid submitting the audio twice.
- With task persistence enabled, historical tasks (expired from memory or from before a restart) are served from the persistence store (including `result`).

### Result Structure

`result` is the offline transcription output. Fields:

| Field | Description |
|-------|-------------|
| `segments[]` | Sentence-level result array; each segment has `start` / `end` (seconds) and `text` |
| `segments[].words` | Optional array of `text`, `start` and `end` (seconds from the beginning of the recording). Omitted when disabled or alignment fails for this segment. |
| `segments[].display_text` | [Normalized Chinese text (experimental)](transcription_EN.md#chinese-itn-rules). Only changed segments have this field. Fall back to the segment’s `text` when absent. Word timings always refer to `text`. |
| `full_text` | Full original transcript, unchanged by ITN. Read normalized text per segment. |
| `language` | Normalized hint or language supplied by the backend. May be `null` when unavailable. |
| `align_enabled` | Word timing is available in the current configuration. Check each segment for `words`. |
| `punc_enabled` | Local restoration is loaded in standard or remote mode, or vLLM supplies native punctuation. Text can already contain punctuation even when this flag is false. |
| `warnings` | Optional list of unique option names. `with_words`, `with_punc` or `diarize` can indicate unavailable output or a failed step. Check the [loaded components](basics_EN.md#choosing-capabilities-by-mode) and individual segments. A voiceprint miss keeps anonymous labels. Both voiceprint thresholds use the existing `speaker_id_threshold/margin` warning. |

A word can have `start == end`. Keep its text, but use the segment for playback because the word has no independent audio interval. Use `segments[].text` for the original spacing and punctuation. Joining the words can lose both.

For partial recognition failures in standard mode, `warnings` includes `asr`. Failed segments retain their time range and `[识别失败]` marker. Only recognized speech appears in `full_text`. Offline vLLM returns the same partial result when some chunks still fail after a prompt echo triggers a retry without hints. In both modes, an error with no usable transcript fails the task or returns HTTP 500 on the synchronous endpoint. Silence still succeeds with an empty result.

With speaker diarization enabled (`enable_speaker`), `result` gains the following fields (absent when disabled; semantics in [Speaker Management](speakers_EN.md#speaker-diarization--voiceprint-identification)):

- `segments[].speaker`: anonymous label `A`/`B`/`C`… in order of first appearance. A sentence without an overlapping speaker window has no label. If a sentence of positive duration lacks a label, `warnings` includes `diarize` and other labels remain intact. A zero-duration sentence alone cannot trigger this warning because it has no overlap to vote on.
- Local vLLM diarization splits the audio at pauses between speakers. All three backends use word times to split a sentence at a word boundary when the speaker clearly changes. Word times are relative to the start of the recording. Untimed segments may include silence and have no label if they span multiple speakers. A speaker with no corresponding transcript also triggers a `diarize` warning. The top-level `speakers` list still contains the detected clusters.
- `segments[].speaker_name`: the real name when a voiceprint matches (only when `identify_speakers=true` and a match is found);
- `segments[].speaker_id` is returned when `return_speaker_id=true` and a voiceprint is matched or enrolled.
- top-level `speakers`: the speaker list — `["A","B"]` for plain diarization; upgraded to a mapping table
  `[{"label","speaker_id","name","score","auto_enrolled"?}]` when voiceprint identification is on (entries with no match have `speaker_id`/`name` set to `null`).

With audio tagging enabled (`--enable-audio-tagging`), `result` gains the following optional fields (absent when disabled):

- `segments[].scene`: the dominant scene string for the segment, one of `silence` / `speech` / `singing` / `music` / `other` (or custom buckets); present only when `scene_enable` is on;
- `segments[].scene_scores`: the segment's average probability per scene bucket `{bucket: prob}` — **independent confidences** (NOT normalized to 1; reflects "speech over background music" coexisting, e.g. `{"speech":0.62,"music":0.31}`);
- top-level `audio_events`: an array of onset/offset-aggregated event segments (NOT per-window) — each entry is `{"label","start_ms","end_ms","confidence"}` where `label` is an AudioSet class, `start_ms`/`end_ms` are integers (milliseconds), and `confidence` (float) is the max probability within the segment.
- An optional form field `scene_preset` (`balanced`/`live`/`music`) overrides the scene-decision preset per request.

```json
{
  "segments": [
    {
      "start": 0.31, "end": 11.76, "text": "...", "scene": "speech",
      "scene_scores": {"speech": 0.62, "music": 0.31, "singing": 0.03}
    }
  ],
  "audio_events": [
    {"label": "Speech", "start_ms": 0, "end_ms": 25920, "confidence": 0.897}
  ]
}
```

## Cancel / Delete Task

```
DELETE /v2/tasks/{task_id}
```

Check that `GET /v2/capabilities` reports `task_history.intent=true`. **Older services may ignore `intent` and delete an archived task.** If the flag is missing, clients tracking progress should continue with GET requests.

```bash
if curl -fsS "$base/capabilities" | jq -e '.task_history.intent == true' >/dev/null; then
  curl -fsS -X DELETE "$base/tasks/$task_id?intent=cancel"
fi
curl -fsS "$base/tasks/$task_id"
```

- `intent=cancel` requests cancellation and preserves history. Archived tasks return the corresponding `already_*` status. A stored-only task still marked `pending` or `processing` returns `409`. Check the final status even after a `cancelled` response.
- `intent=delete` permanently removes the shared record and result. Ask for confirmation and send it only when `can_delete=true`. Success returns `deleted`. Tasks still in memory or awaiting archival return `409`.
- Both intents return `not_found` for an unknown ID. An invalid intent returns `422`. A history store error during an explicit operation returns `503`. Check the current state before retrying.

Example cancellation response:

```json
{"task_id": "550e8400-...", "status": "cancelled", "message": "任务已取消"}
```

**Omitting `intent` or using v1** preserves the following legacy behavior.

| Task State | Behavior | Returned `status` |
|-----------|----------|-------------------|
| `pending` | Cancelled immediately | `cancelled` |
| `processing` | Cancellation requested. Processing stops after in-flight inference exits. The terminal task may contain partial results. | `cancelled` |
| `completed` / `failed` / `cancelled` | No state change | `already_completed` / `already_failed` / `already_cancelled` |
| Historical task existing only in the persistence store | **Deletes the record** (requires `enable_task_store`) | `deleted` |
| Unknown | - | `not_found` |

## How Task Persistence Affects the API

With `enable_task_store` on (see the [configuration reference](../../configuration_EN.md#offline-task-persistence-tasksdb)):

- **Results survive restarts**: `GET /tasks/{id}` still returns the full `result` for tasks completed before a restart (persistence store is queried on memory miss).
- **Restart reconciliation**: tasks left unfinished (`pending` / `processing`) at the previous shutdown are marked `failed` with `error` set to `"service restarted"`. They are **not** re-run automatically.
- **History query**: `GET /tasks?history=true&limit=N` merges historical tasks from the store.
- **History deletion**: `DELETE /tasks/{id}` deletes the record of a task that exists only in the store (returns `deleted`).
- **Retention cleanup**: terminal records older than `task_retention_days` (default 7 days) are removed at service startup.

When off (built-in default): tasks live in memory only — terminal results are kept for 1 hour and lost on restart.
