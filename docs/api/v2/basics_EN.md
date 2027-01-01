# Basics (v2)

[← API v2 overview](../v2_EN.md) ｜ [中文](basics.md) | **English**

Service probing, capability declaration, and authentication conventions. All endpoints are prefixed with `/v2`. Default base URL: `http://127.0.0.1:8765`.

[Runnable examples for synchronous transcription, asynchronous tasks and realtime streaming (Chinese)](../../../asr-service/scripts/e2e/README.md#三条最小集成示例)

## Table of Contents

- [Authentication](#authentication)
- [Service Entry `GET /`](#service-entry)
- [Service Status](#service-status)
  - [Health Check `GET /v2/health`](#health-check)
  - [Capabilities `GET /v2/capabilities`](#capabilities)
  - [Deployment policy `GET /v2/policy`](#deployment-policy)

---

## Authentication

When an API key is configured (startup parameter `--api-key` / config key `api_key` / environment variable `ASR_API_KEY`, see the [configuration reference](../../configuration_EN.md)), **offline transcription and task endpoints** require a Bearer Token, otherwise `401` is returned:

```bash
curl -H "Authorization: Bearer $ASR_API_KEY" http://127.0.0.1:8765/v2/tasks
```

- `GET /health` and `GET /capabilities` do not require authentication (for probing).
- WebSocket authentication is described in [Transcription · Authentication](transcription_EN.md#authentication).
- Speaker management `/v2/speakers*` endpoints **all enforce Bearer authentication** (the voiceprint database is entirely unavailable when the server has no `api_key`), see [Speaker Management](speakers_EN.md#voiceprint-database-endpoints).
- `GET /v2/policy` follows task authentication. With no key configured, tasks and policy are open and the voiceprint database is unavailable.

## Service Entry

```
GET /
```

With `--web` and a working file page, the main service returns a `307` redirect to `/web-ui`. With the UI disabled or its entry files missing, it returns a JSON service index. The [standalone web host](../../webui_EN.md#deployment) serves only the UI. A same-origin proxy forwards API requests.

```json
{
  "service": "Qwen3-ASR Service",
  "version": "2.0.0",
  "mode": "standard",
  "health": "/v2/health",
  "capabilities": "/v2/capabilities",
  "web_ui": "未启用，启动加 --web 开启 / disabled, start with --web"
}
```

## Service Status

### Health Check

```
GET /v2/health
```

```json
{
  "status": "ready",
  "mode": "standard",
  "device": "cuda",
  "model_size": "0.6b",
  "align_enabled": true,
  "punc_enabled": false,
  "speaker_enabled": false,
  "speaker_db_enabled": false,
  "asr_backend": "qwen_asr",
  "vad_backend": "pytorch",
  "punc_backend": "disabled",
  "config_file": "config.yaml",
  "capabilities": {
    "mode": "standard",
    "offline_api": true,
    "task_history": {"paged": true, "intent": true, "policy": true},
    "word_timestamps": true,
    "speaker_labels": false,
    "speaker_identification": false,
    "audio_tagging": false,
    "scene": false,
    "stream": {
      "enabled": true,
      "backend": "vad-offline",
      "language_hint": true,
      "chunk_size_tunable": false,
      "scene_preset_tunable": false,
      "path": "/v2/asr/stream",
      "partial_results": false,
      "word_timestamps": true,
      "speaker_labels": false,
      "scene": false
    }
  }
}
```

| Field | Description |
|-------|-------------|
| status | Service status, `ready` means operational (503 when not ready) |
| mode | Serving mode: `standard` / `vllm` / `remote` |
| device | Running device: `cuda` / `cpu` |
| model_size | ASR model size: `0.6b` / `1.7b` |
| align_enabled | Availability of offline word timestamps, including explicit upstream support |
| punc_enabled | Local restoration in standard and remote modes, native punctuation in vLLM |
| speaker_enabled | Whether speaker diarization is enabled (`enable_speaker`) |
| speaker_db_enabled | Whether the voiceprint database is available (enabled and model_tag matches) |
| asr_backend | ASR backend: `qwen_asr` / `openvino` / `vllm` / `remote` |
| vad_backend | VAD backend: `pytorch` / `onnx` |
| punc_backend | Punctuation backend: `pytorch` / `onnx` / `disabled` |
| config_file | Name of the active config file (`null` = no config file loaded) |
| capabilities | Capability summary, same as `GET /capabilities` |

> In vLLM mode, inspect `align_enabled` for offline alignment and `stream.word_timestamps` for realtime alignment.

### Capabilities

```
GET /v2/capabilities
```

This example uses standard mode with Qwen Transformers, both compatibility APIs and whole-utterance streaming enabled, and ITN disabled. Standard mode with OpenVINO does not support context or hotwords. See [offline options by backend](../../deployment_EN.md#experimental-offline-options).

```json
{
  "mode": "standard",
  "offline_api": true,
  "languages_auto": true,
  "features": {
    "vad": {"native": false, "auxiliary": "fsmn", "can_disable": false},
    "punctuation": {"native": true, "auxiliary": null, "can_disable": false},
    "word_timestamps": {"native": true, "auxiliary": "aligner", "can_disable": true},
    "context": {"native": true, "auxiliary": null, "can_disable": true},
    "hotwords": {"native": false, "auxiliary": "context", "can_disable": true},
    "itn": {"native": false, "auxiliary": null, "can_disable": true},
    "speaker_labels": {"native": false, "auxiliary": "speaker", "can_disable": true},
    "partial_results": {"native": false, "auxiliary": null, "can_disable": false}
  },
  "compat": {"openai": true, "dashscope": true, "realtime": true, "realtime_partial": false,
             "realtime_protocols": ["openai", "paraformer", "qwen"]},
  "task_history": {"paged": true, "intent": true, "policy": true},
  "word_timestamps": true,
  "speaker_labels": true,
  "speaker_identification": false,
  "audio_tagging": true,
  "scene": true,
  "stream": {
    "enabled": true,
    "backend": "vad-offline",
    "language_hint": true,
    "chunk_size_tunable": false,
    "scene_preset_tunable": true,
    "path": "/v2/asr/stream",
    "partial_results": false,
    "word_timestamps": true,
    "speaker_labels": true,
    "scene": true
  },
  "defaults": {
    "max_segment": 5, "max_end_silence_ms": 800, "max_segment_sec": 12,
    "speaker_threshold": 0.5, "speaker_id_threshold": 0.45, "speaker_id_margin": 0.1,
    "energy_floor_dbfs": -50.0, "snr_min_db": 6.0
  }
}
```

| Field | Description |
|-------|-------------|
| word_timestamps | Whether offline transcription can return word times with the loaded components. For realtime, check `stream.word_timestamps`. |
| speaker_labels | Whether speaker diarization is enabled (offline capability; see `stream.speaker_labels` for realtime) |
| speaker_identification | Whether voiceprint real-name identification is available (enrollment / identify / transcription integration) |
| audio_tagging | Whether audio tagging is enabled (`--enable-audio-tagging`; gates `POST /v2/audio/tag` and the offline `audio_events` field) |
| scene | Whether scene detection is available (the offline `segments[].scene` field) |
| stream.enabled | Whether the real-time endpoint is mounted (standard and remote require `--enable-stream`; vLLM always mounts it) |
| compat | `openai` and `dashscope` indicate which HTTP endpoints are mounted. `realtime` indicates at least one compatible WebSocket endpoint. `realtime_partial` indicates incremental results on those endpoints. |
| compat.realtime_protocols | Mounted WebSocket adapters. OpenAI enables `openai`. DashScope enables both `paraformer` and `qwen`. An empty list means none are mounted. |
| stream.language_hint | Whether the session accepts a language hint. The incremental remote backend detects the language automatically. A hint does not guarantee the detected language. |
| stream.chunk_size_tunable | Whether `start.chunk_size_sec` can override the decoding chunk duration. Only `vllm-native` supports this, from 0.5 to 5 seconds inclusive. |
| stream.scene_preset_tunable | Whether `start.scene_preset` can override the scene preset. Requires the whole-utterance backend with scene detection active. See `scene_presets` for the available names. |
| task_history | `paged` enables [pagination and search](tasks_EN.md#pagination-and-search), `intent` separates [cancellation from deletion](tasks_EN.md#cancel--delete-task), and `policy` enables [deployment policy](#deployment-policy). Use each extension only when its flag is explicitly `true`. |
| stream.backend | `vad-offline` / `remote-qwen-streaming` / `vllm-native` |
| stream.max_sessions | Concurrent session limit (0 when disabled, 1 for the remote streaming demo) |
| stream.partial_results | Whether intermediate `partial` results are produced (false for vad-offline) |
| stream.word_timestamps | Word timing in `final`. Requires standard mode with alignment loaded. |
| stream.speaker_labels | Whether real-time `final` carries speaker labels |
| stream.scene | Whether the real-time stream emits `scene` messages |
| defaults | Current effective defaults of the overridable params (real-time `start` fields / offline Form fields), reflecting actual config; used by the Web UI for input placeholders |

### Choosing capabilities by mode

`GET /v2/health` returns the same `capabilities` as `GET /v2/capabilities`. Python exposes the offline subset through `service.capabilities`. In the native WebSocket handshake, `session.created.capabilities.features` corresponds to `stream.features` over HTTP. Check `stream.enabled` before connecting.

| Path | Speech boundaries | Punctuation | Word times | Speaker labels | Partial results |
| --- | --- | --- | --- | --- | --- |
| Standard offline | FSMN | Native, optional local restoration | CUDA with alignment | Optional | No |
| vLLM offline | Silero speech detection, energy VAD for diarization | Native | With alignment | Optional | No |
| Remote offline | FSMN | Upstream, optional local restoration | Upstream or local alignment | Optional | No |
| Standard whole utterances | FSMN | Native, optional local restoration | With alignment | Optional, short utterances can remain unlabeled | No |
| Remote whole utterances | FSMN | Upstream, optional local restoration | No | No | No |
| Native vLLM streaming | Energy endpoint and Silero speech detection | Native | No | No | Yes |
| Remote streaming | Energy endpoint and FSMN speech detection | Separate streaming server | No | No | Yes, one session |

Both offline `features` and real-time `stream.features` describe `vad`, `punctuation`, `word_timestamps`, `speaker_labels` and `partial_results`. The `context`, `hotwords` and `itn` entries appear only in offline `features`. Each entry has three fields. A remote deployment with a local aligner can report the following for `features.word_timestamps`.

```json
{"native": null, "auxiliary": "aligner", "can_disable": true}
```

- `native` describes what the transcription backend can return. `null` means unconfirmed. The upstream `/models` list confirms only a model alias. Remote offline `languages_auto=false` means the gateway cannot guarantee language detection. It still accepts valid detected languages.
- `auxiliary` names an active component such as `fsmn`, `energy`, `punc`, `aligner` or `speaker`. Disabled or failed components report `null`. The local Qwen backend and fallback path can share one aligner.
- For [offline transcription enhancements](transcription_EN.md#experimental-offline-options), check for `features.context.native` set to `true` for scene hints, `features.hotwords.auxiliary` set to `context` for terms passed through the prompt, and `features.itn.auxiliary` set to `wetext` for normalized Chinese text. Treat missing entries on older servers as unavailable.
- vLLM reports `vad.auxiliary` as `silero` for offline deployments without speaker support and `silero+energy` for offline deployments with speaker support and for native streaming.
- Incremental remote streaming now reports `fsmn+energy` in `stream.features.vad.auxiliary` (previously `energy`). It reuses the gateway's existing FSMN weights. Offline and whole-utterance remote modes still report `fsmn`.
- `can_disable` indicates whether the caller can guarantee that an output or step is off. Use `with_words=false` and `diarize=false` to omit word times and speaker labels. The latter skips vLLM offline speaker VAD while keeping speech detection active. `with_punc=false` skips restoration and preserves native punctuation. Deployment selects streaming endpoints and partial results.

One missing result leaves these declarations unchanged. Check each segment and compare [the request options](transcription_EN.md#submit-asr-task) with [result warnings](tasks_EN.md#result-structure).

### Deployment policy

Check `task_history.policy` first. Treat retention and automatic enrollment as unknown on v1 and older v2 services without this flag. The endpoint works with persistence disabled. Omit the header when authentication is off.

```bash
curl -fsS -H "Authorization: Bearer $ASR_API_KEY" http://127.0.0.1:8765/v2/policy
```

| Field | Meaning |
| --- | --- |
| `task_persistence` | Whether the service has a persistent task store |
| `task_retention_days` | `null` without persistence, `0` for no automatic cleanup. A positive value removes terminal records older than this many days at startup, measured from completion |
| `task_result_ttl_seconds`, `task_cleanup_interval_seconds` | In-memory retention for terminal results and the cleanup scan interval, both in seconds |
| `max_upload_bytes` | Maximum bytes per file. A proxy may also limit the whole request body |
| `speaker_auto_enroll`, `stream_speaker_auto_enroll` | Automatic voiceprint enrollment for offline and realtime identification, respectively |
| `speaker_store_audio` | Whether manual enrollment and sample additions retain the audio |

Voiceprint flags are `null` when their corresponding capability is unavailable. The endpoint returns `503` if the task service is unready. It is read-only and returns only the fields above.
