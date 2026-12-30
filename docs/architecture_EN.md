# Qwen3-ASR Service architecture

[中文](architecture.md) | **English** · [Deployment](deployment_EN.md) · [API v2](api/v2_EN.md) · [Web UI](webui_EN.md)

Follow a meeting recording from the browser to the transcript. The server accepts a file, schedules work, finds speech, transcribes it and places words and speakers on a timeline. **The entry point determines how you receive the result. The serving mode determines where recognition runs. The loaded components determine what extra information is available.**

## How an integration reaches the model

![Direct and queued calls share one offline inference slot. WebSocket connections have separate session state.](images/architecture-en.svg)

### Four ways to submit the same file

| Use case | Call | Read the result | When busy |
| --- | --- | --- | --- |
| Short recording, caller can wait | `POST /v2/asr/sync` | HTTP 200 body with `full_text` and `segments` | 503 if the slot is taken, 504 if the wait times out |
| Longer recording, progress or cancellation | `POST /v2/asr` | Save `task_id`, poll `GET /v2/tasks/{task_id}` and read `result` on completion | Bounded queue |
| Direct processing inside Python | `service.transcribe(path)` | Dictionary with the synchronous response structure | Raises `OfflineBusy` |
| Python task management | `service.submit(path)` | `service.tasks.wait_done(id, timeout=30)` returns `None` if still waiting | Queue in that instance |

[Native HTTP](api/v2/transcription_EN.md) and [Python](development_EN.md#call-the-offline-pipeline-from-python) share request validation and engine assembly. `open_offline()` loads engines in the calling process. Reuse the instance for multiple files. Direct Python calls need no task thread or task database. To use an existing server, use an HTTP client.

**One offline slot per set of engines.** Direct calls try to acquire the slot immediately. A queued worker can wait. Cancellation, timeout or disconnect asks the pipeline to skip subsequent work. In-flight inference must exit before the slot is released. The service cleans up uploaded copies. Python callers own their input files and must keep them until processing ends.

### Where the Web UI and compatible protocols fit

- **Web UI** submits files sequentially and polls tasks. The task queue shows records visible to the current credentials. Live transcription connects to `/v2/asr/stream`. Both use the public v2 interface.
- **OpenAI** file transcription queues a task, waits and converts the result. Even SSE starts after transcription. For realtime, consume deltas as provisional text and use the completed transcript as authoritative.
- **DashScope** file recognition accepts URLs, downloads each recording and submits child tasks. Use the compatible task ID for status and result URLs. Paraformer and Qwen have separate realtime message formats.
- **Older clients** can keep using [v1 task routes](api/v1_EN.md). Native synchronous transcription is exclusive to v2. Each [compatibility adapter](api/compat_EN.md) has its own switch, identifiers and response contract.

## Where recognition runs

| Startup mode | Main model | File pipeline | Choose it for |
| --- | --- | --- | --- |
| `standard` + CUDA | Local Transformers | `ASRPipeline.run` | GPU inference, whole utterances or word timings |
| `standard` + CPU | Local OpenVINO | `ASRPipeline.run` | CPU hosts that need sentence timings |
| `vllm` | Local vLLM on CUDA | `run_vllm_offline` | Incremental live text or an isolated vLLM runtime |
| `remote` | Independent HTTP service | `ASRPipeline.run` | Local segmentation and post-processing with recognition in another process or host |

Choose `--serve-mode` at startup. Model, device and upstream addresses belong to the service process. Individual requests can select language, segmentation and available features. Switching the main model requires a restart or routing to another instance. A standalone UI can be upgraded independently.

![A CPU gateway receives a file, checks the upstream model ID, sends WAV chunks and processes the returned text locally.](images/gateway-en.svg)

**Check the direction of each HTTP call.** `--enable-openai-api` accepts OpenAI-compatible clients. `--serve-mode remote` sends audio to an upstream recognizer. At startup the gateway calls `GET /models` under `remote_base_url` (typically ending in `/v1`) and checks `remote_model`. It then uploads WAV chunks to `POST /audio/transcriptions`. A chat-only endpoint cannot serve this workflow.

The gateway still needs FFmpeg and local FSMN speech detection weights. Load alignment, speaker and punctuation models as needed. `ASR_API_KEY` authenticates callers to the gateway. `ASR_REMOTE_API_KEY` authenticates the gateway to the file backend. Confirm the recordings may go to that upstream. See [CPU gateway setup](deployment_EN.md#cpu-gateway-with-an-independent-file-transcription-server).

## Processing pipeline

### Why model chunks and subtitle lines differ

1. **Normalize audio.** FFmpeg converts the file to mono 16 kHz audio. Standard and remote use FSMN to find speech and merge spans into bounded chunks. Local vLLM checks for speech with Silero. With diarization enabled, Silero locates speech and energy detection helps merge spans across brief pauses and select turn boundaries.
2. **Recognize chunks.** Each engine normalizes its output into `ASRResult` with text, optional language, chunk ID and word times relative to the chunk start. The remote engine converts upstream text and timing formats.
3. **Fill gaps.** Keep existing punctuation. Restore it only where needed. Check word order, text coverage and timing bounds per chunk. For remote recognition, `--remote-word-timestamps` requests upstream timings and `--remote-enable-align` fills missing or invalid chunks locally. The switches are independent.
4. **Restore the recording timeline.** A word 1.2 seconds into a chunk that begins at 38 seconds starts at 39.2 seconds in the transcript. Punctuation, pauses, word boundaries and speaker turns guide sentence breaks. A sentence can span chunks, and a chunk can contain several sentences.
5. **Label and assemble.** CAM++ embeddings help distinguish anonymous speakers. Matching a name requires the voiceprint library, authentication and an identification request. Sound events can overlap speech. Use `POST /v2/audio/tag` for tagging alone. Inspect actual segment fields and `warnings`.

**When the last word overruns a chunk.** The local aligner predicts on a time grid. If a word starts inside the recording and ends on the first grid point covering the chunk end, the service clips that end to the audio. For a later grid point, it can retry once with one grid interval of silence added only to the alignment input. The retry must preserve all preceding words and timestamps and the final word and its start. Only an end on the original covering grid point is accepted. If verification fails, the transcript remains available and the affected segment omits `words`.

**When a length limit isolates a zero-duration word.** A split introduced by `max_segment` can move back one timed word within the same clause if each side still contains a timed word and the resulting span fits the limit. This preserves word times and gives each segment audio for speaker voting. A standalone sentence with no duration still has no basis for a speaker label.

### Did the result include everything requested?

Read `GET /v2/capabilities` first. Top-level flags describe offline transcription. Check `stream` for live features. Within `features`, `native` describes backend support (`null` means unknown), `auxiliary` names a supporting component and `can_disable` indicates whether a caller can turn the feature off. Then inspect `warnings`, `segments[].words` and `segments[].speaker` in the [result](api/v2/tasks_EN.md#result-structure).

For example, suppose the upstream returns only text for a three-sentence conversation. The client requests both `with_words=true` and `diarize=true`. The table shows the expected result when the selected components process all three sentences successfully.

| Gateway components | Word timings | Speaker labels | Warnings |
| --- | --- | --- | --- |
| Neither | No | No | `with_words`, `diarize` |
| Aligner only | Yes | No | `diarize` |
| Diarization only | No | Yes | `with_words` |
| Both | Yes | Yes | None |

**Silence, missing features and inference failures differ.** Silence can produce an empty successful transcript. Missing timings or speaker labels can leave text intact with warnings. In standard mode, partial chunk failure preserves successful segments and marks failed spans with an `asr` warning in native results. OpenAI file transcription reports an error. Total failure returns 500 for native sync, upstream failure returns 502 and queued jobs enter `failed`.

### When does live text appear?

![Event order for the same speech. A whole-utterance session waits for a final while incremental sessions first revise partial text.](images/stream-en.svg)

The diagram shows order, not elapsed time. After `session.created`, send `start` and audio frames. Replace provisional text with the latest `partial` for that utterance and commit it on `final`. After sending `stop`, keep reading until `session.closed` to receive the last utterance. File timestamps use seconds. Native live utterance boundaries use milliseconds.

| `stream.backend` | Output | Limits |
| --- | --- | --- |
| `vad-offline` | `final` after endpoint detection | Standard can include word timings and speaker labels when configured. Remote reuses the file backend without either live feature |
| `vllm-native` | `partial` and `final` | Local vLLM incremental decoding without live word timings or speaker labels |
| `remote-qwen-streaming` | `partial` and `final` | Additional `--remote-stream-url`, one session per upstream demo, automatic language detection, no live word timings or speaker labels |

Streaming bypasses the file queue but can share models and hardware with offline work. Check `stream.enabled`, `stream.partial_results` and the session capabilities. Unsupported parameters can trigger `params_ignored`. See the [live protocol](api/v2/transcription_EN.md#real-time-transcription) and [capability matrix](api/v2/basics_EN.md#choosing-capabilities-by-mode).

## Project structure

Start in [asr-service/app](../asr-service/app). These modules can run in a single process.

| Question | Start here | Follow |
| --- | --- | --- |
| Which settings won? | [main.py](../asr-service/app/main.py), [utils](../asr-service/app/utils) | `arg_schema.py` defines options, `config_file.py` merges configuration, `validation.py` checks requests |
| How do Python and HTTP load engines? | [offline.py](../asr-service/app/offline.py), [runtime/assembly.py](../asr-service/app/runtime/assembly.py) | Engine selection, context exit and resource cleanup |
| Who shapes responses? | [api](../asr-service/app/api) | `routes.py`, `ws_routes.py`, `common_routes.py` and protocol adapters under `compat/` |
| What manages waiting, cancellation and expiry? | [runtime](../asr-service/app/runtime) | `offline.py` owns admission, `task_manager.py` the queue, `task_store.py` SQLite |
| How do text, times and speakers come together? | [pipeline](../asr-service/app/pipeline), [engines](../asr-service/app/engines) | `asr_pipeline.py`, `sentence_segmenter.py`, `offline_auxiliary.py` and `asr_result.py`. Also see `runtime/vllm_offline.py` |
| Where do partials come from? | [Stream sessions](../asr-service/app/runtime) | `stream_session.py`, `vllm_stream_session.py`, `remote_stream_session.py` |
| How can the UI run independently? | [web](../asr-service/app/web) | `mount.py` registers routes, `standalone.py` runs the web host, `assets/` loads features on demand. Markdown loads on first help access |

## Key design decisions

- **Three UI options.** Bundled mode serves UI and API on the same port. `--no-web` disables the UI. The CPU `--target api` build also removes the web files and docs. A standalone UI uses a same-origin proxy to route `/web-ui` to the web host and `/v2/` to ASR, including WebSocket upgrades. See [deployment and rollback](webui_EN.md#deployment).
- **Task history and browser edits have different lifetimes.** With persistence enabled, `data/tasks.db` stores results. Unfinished jobs become failed on restart. `/web-ui?task=TASK_ID` reloads the server record. It cannot restore the local playback file or unsaved edits.
- **Model weights and identity data are separate.** `models/` stores weights. `data/speakers.db` stores voiceprint records. Back up configuration and data before replacing images. Protect the library and any retained enrollment audio. `GET /v2/policy` describes retention and enrollment settings.
- **Integration examples.** Reuse a model in your process with the [Python offline example](../asr-service/examples/offline.py) or call a running service with the [gateway client](../asr-service/examples/gateway.py).
