# Qwen3-ASR Service API Reference (v1, legacy version)

[中文](v1.md) | **English**

v1 is kept for legacy clients. **New integrations should use the [v2 reference](v2_EN.md) (default version).**

## Relationship with v2

v1 retains legacy task behavior. When moving to [v2](v2_EN.md), check `GET /v2/capabilities` first. The `task_history` flags indicate support for paging, explicit cancellation and deletion, and policy queries.

| v1 path | Migration notes |
| --- | --- |
| `POST /v1/asr` | Accepts the same offline submission options as v2 and returns a `task_id` |
| `POST /v1/audio/tag` | Shares the [audio tagging](v2/transcription_EN.md#audio-tagging) handler with v2. Requires `audio_tagging` |
| `GET /v1/tasks` | Accepts `status`, `history` and `limit`. Use [v2 task management](v2/tasks_EN.md) for filename filtering and cursor pagination |
| `GET /v1/tasks/{task_id}` | A history read failure can appear as `not_found` in v1. v2 returns HTTP 503 so you can retry the same ID |
| `DELETE /v1/tasks/{task_id}` | Selects the operation by task state and can delete a record found only in history. Use [v2](v2/tasks_EN.md) with explicit `intent` when supported to restrict the operation |
| `GET /v1/health`, `GET /v1/capabilities` | Public. The capabilities omit `task_history` |

When an API key is configured, send `Authorization: Bearer <key>` on offline requests.

## v1-only: Deprecated Task Query Alias

```
GET /v1/asr/{task_id}
```

A historical alias of `GET /v1/tasks/{task_id}` with identical behavior. **Marked deprecated and kept in v1 only** — v2 does not provide it. For legacy clients in transition; please migrate.

## Not Available in v1

- [Deployment policy](v2/basics_EN.md#deployment-policy) is available through `GET /v2/policy` for upload limits, retention and auto-enrollment settings.
- [Synchronous transcription](v2/transcription_EN.md#synchronous-transcription) requires `POST /v2/asr/sync`.
- **Real-time transcription**: `WS /v2/asr/stream` is provided in the v2 namespace only (single unified endpoint, no v1 variant). See [v2 reference · Real-time Transcription](v2/transcription_EN.md#real-time-transcription).
- **Speaker management**: `/v2/speakers*` (voiceprint enrollment/identification/management) is provided in the v2 namespace only. See [v2 reference · Speaker Management](v2/speakers_EN.md#voiceprint-database-endpoints). Note that because v1/v2 share the implementation, once speaker diarization / voiceprint identification is enabled, the `identify_speakers` parameter on `POST /v1/asr` and the `speaker` / `speaker_name` / `speakers` fields in offline results also take effect in v1 (additive, see below).

## Versioning Conventions

Shared submission and result formats can gain optional fields such as `wav_name` and `segments[].speaker`. Legacy clients can ignore unknown fields. For new integrations, check the v2 capabilities and the individual endpoint contract.
