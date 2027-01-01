# Qwen3-ASR Service API Reference (v2, default version)

[中文](v2.md) | **English**

All endpoints are prefixed with `/v2`. Default base URL: `http://127.0.0.1:8765`.

Use the [architecture diagrams](../architecture_EN.md) to choose a call path, or [ask an agent to install or connect](../../README.md#use-an-ai-agent). Legacy clients can continue using [v1](v1_EN.md). Check paging, deletion and history lookup differences before migrating.

> While the service is running, `http://127.0.0.1:8765/docs` opens Swagger UI (FastAPI's auto-generated interactive API playground). Note: this link only works against a running service — it won't navigate when reading this document on GitHub — and the Swagger page loads its static assets from a public CDN, so it won't render in offline environments.

## Contents

API v2 is split into four sub-documents by function:

| Sub-document | Contents |
|--------------|----------|
| [Basics](v2/basics_EN.md) | Authentication, service entry `GET /`, health check `GET /v2/health`, capabilities `GET /v2/capabilities`, deployment policy `GET /v2/policy` |
| [Transcription](v2/transcription_EN.md) | Synchronous transcription `POST /v2/asr/sync`, task submission `POST /v2/asr`, real-time transcription `WS /v2/asr/stream`, [audio tagging](v2/transcription_EN.md#audio-tagging) `POST /v2/audio/tag` |
| [Task Management](v2/tasks_EN.md) | Pagination, search, task details, cancellation, deletion, transcript fields and persistence |
| [Speaker Management](v2/speakers_EN.md) | Speaker diarization & voiceprint identification, voiceprint database endpoints `/v2/speakers*` |

[Experimental offline options](v2/transcription_EN.md#experimental-offline-options) let you supply `context` and `hotwords` and request normalized Chinese text with `with_itn`. Check [backend support](../deployment_EN.md#experimental-offline-options) first. For each segment, read [`display_text`](v2/tasks_EN.md#result-structure) when present and fall back to `text` otherwise.

> For OpenAI and DashScope clients, check the [compatibility routes](compat_EN.md), fields, events and task IDs. Enable the corresponding protocol on the server.

## Authentication at a glance

When an API key is configured, **offline transcription, audio tagging, tasks and deployment policy** require a Bearer token. Missing or invalid credentials return `401`. The `GET /v2/health` and `GET /v2/capabilities` endpoints are public. See [Authentication](v2/basics_EN.md#authentication) for the separate WebSocket and speaker-management rules.

```bash
curl -fsS -H "Authorization: Bearer $ASR_API_KEY" http://127.0.0.1:8765/v2/tasks
```

## Typical call flows

- Use [`POST /v2/asr/sync`](v2/transcription_EN.md#synchronous-transcription) to get the result directly without creating a task.
- **Task submission**: [`POST /v2/asr`](v2/transcription_EN.md#submit-asr-task) to submit audio and get a `task_id` → poll [`GET /v2/tasks/{task_id}`](v2/tasks_EN.md#get-task-detail) for the result.
- **Real-time transcription**: probe [`GET /v2/capabilities`](v2/basics_EN.md#capabilities) for `stream.enabled` → open [`WS /v2/asr/stream`](v2/transcription_EN.md#real-time-transcription), push PCM audio frames and receive `final` sentence by sentence.
- **Speakers.** Diarization assigns anonymous labels. `identify_speakers=true` invokes the [voiceprint database](v2/speakers_EN.md#speaker-diarization--voiceprint-identification) and can enroll speakers automatically. Check permission and the [deployment policy](v2/basics_EN.md#deployment-policy) first.
