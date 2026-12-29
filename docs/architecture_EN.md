# Qwen3-ASR Service Architecture

[中文](architecture.md) | **English**

## How an integration reaches the model

The standard and vLLM modes load Qwen3-ASR locally. Standard uses Transformers on GPU or OpenVINO on CPU. The vLLM mode loads its own CUDA engine. OpenAI and DashScope compatibility expose inbound APIs. Each protocol has its own enable switch. The Web UI is optional (`--web` / `--no-web`).

The HTTP service and [Python entry point](development_EN.md#call-the-offline-pipeline-from-python) share offline engine setup and request validation. Standard and remote use `ASRPipeline.run`. Local vLLM uses `run_vllm_offline`. Each set of engines handles one offline inference at a time.

- `POST /v2/asr/sync` and `service.transcribe` return the transcription directly without creating a task. A busy slot returns HTTP 503 or raises `OfflineBusy`, respectively.
- `POST /v2/asr` and `service.submit` queue a task. Its `result` has the same structure after completion. OpenAI-compatible synchronous transcription still submits a task, waits and converts the result to OpenAI format.

Python callers own their input files. The service cleans up HTTP uploads. A timeout or disconnect requests cooperative cancellation. The slot and uploaded file are released only after in-flight inference exits.

Remote mode sends each VAD chunk to the HTTP transcription service. It accepts plain text, the Qwen language prefix and verified word times in chunk-relative seconds. `--remote-word-timestamps` requests word times from a compatible upstream. `--remote-enable-align` adds local alignment for missing or invalid chunks. Standard and remote share the whole-utterance VAD path. Remote incremental decoding requires a separate `--remote-stream-url` service. Local vLLM uses its native decoder. See [capabilities by mode](api/v2/basics_EN.md#choosing-capabilities-by-mode).

## Project Structure

```
asr-service/
├── app/
│   ├── main.py                    # Service entry (argument parsing + serve-mode assembly)
│   ├── offline.py                 # Python offline entry point and task lifecycle
│   ├── config.py                  # Global configuration
│   ├── api/
│   │   ├── routes.py              # Offline batch routes (v1/v2 factory)
│   │   ├── common_routes.py       # health / capabilities shared routes
│   │   ├── ws_routes.py           # Real-time transcription WebSocket endpoint
│   │   ├── speaker_routes.py      # Voiceprint DB management/recognition (/v2/speakers*)
│   │   ├── schemas.py             # Request/response data models
│   │   ├── ws_schemas.py          # Real-time envelope message models
│   │   └── compat/                # OpenAI / DashScope compat layer (/compat/*, see Dev Guide)
│   │       ├── openai_routes.py / openai_ws_routes.py        # OpenAI offline + realtime
│   │       ├── dashscope_routes.py / dashscope_ws_routes.py  # DashScope offline + realtime
│   │       ├── ws_bridge.py       # Shared realtime-WS skeleton (adapter-driven translation)
│   │       └── mappers.py / errors.py / fetch.py / schemas.py # mapping / error envelopes / SSRF download / models
│   ├── engines/
│   │   ├── qwen_asr_engine.py     # Qwen3-ASR recognition engine (GPU)
│   │   ├── openvino_asr_engine.py # OpenVINO ASR engine (CPU)
│   │   ├── processor_numpy.py     # Pure NumPy Mel extraction + BPE decoding
│   │   ├── remote_asr_engine.py   # Remote HTTP language and word-time conversion
│   │   ├── vad_engine.py          # FSMN-VAD voice activity detection engine
│   │   ├── streaming_vad_engine.py # Per-session VAD state and millisecond events
│   │   └── punc_engine.py         # CT-Transformer punctuation engine
│   ├── pipeline/
│   │   ├── asr_pipeline.py        # ASR pipeline orchestration
│   │   ├── offline_auxiliary.py   # Offline speaker labels and missing-output checks
│   │   └── audio_preprocessor.py  # ffmpeg format conversion
│   ├── runtime/
│   │   ├── device.py              # Device detection and selection
│   │   ├── capabilities.py        # Feature sources and per-mode controls
│   │   ├── assembly.py            # Shared offline engine setup for HTTP and Python
│   │   ├── offline.py             # Shared inference slot for direct calls and tasks
│   │   ├── task_manager.py        # Task queue management
│   │   ├── task_store.py          # Offline task persistence (tasks.db)
│   │   └── stream_session.py      # Real-time session (online VAD segmentation)
│   ├── web/
│   │   ├── views.py               # Web UI routes (pages + docs center)
│   │   ├── page.py                # Page loading
│   │   ├── docs_site.py           # Docs center (server-side Markdown rendering)
│   │   ├── docs_template.html     # Docs center page template
│   │   ├── index.html             # Offline transcription demo page (Vue 3 + Naive UI)
│   │   ├── stream.html            # Real-time transcription test page (Vue 3 + Naive UI)
│   │   └── assets/                # Frontend static assets (vendored Vue/Naive UI UMD + page JS + AudioWorklet)
│   └── utils/
│       ├── logger.py              # Logging configuration
│       ├── arg_schema.py          # Single startup-parameter schema (argparse/config file)
│       ├── config_file.py         # config.yaml discovery/bootstrap/validation/merge
│       ├── model_manager.py       # Model download management
│       └── openvino_model_downloader.py  # OpenVINO model download
├── models/                        # Model storage (auto-downloaded, not committed)
├── data/                          # Task persistence database (tasks.db, not committed)
├── cache/                         # Runtime cache (uploads, audio segments)
├── logs/                          # Log files
├── scripts/                       # Dev/research scripts
│   └── e2e/                       # Compat-API end-to-end smoke (isolated venv, one-shot run.sh)
├── setup.sh / setup.ps1           # Environment initialization
├── start.sh / start.ps1           # Service startup
├── config.example.yaml            # Config template (auto-copied to config.yaml on first run)
└── requirements.txt               # Dependencies

# Project root
├── manage.sh / manage.ps1                # Interactive management script (Compose / venv / start service)
├── docker/                         # Docker assets directory (centralized, keeps root clean)
│   ├── Dockerfile / Dockerfile.cpu     # GPU / CPU image build
│   ├── docker-compose.yml / *.cpu.yml  # Docker Compose orchestration
│   ├── build.sh                        # Image build script
│   └── DOCKERHUB.md                    # Docker Hub page copy
└── .dockerignore                   # Build-context filter (must sit at root with the context)
```

## Processing Pipeline

**GPU mode:**

```
Audio File → ffmpeg convert (16kHz WAV) → VAD segmentation → Segment merge → ASR recognition → [Punctuation] → Output
                                          (FSMN-VAD)         (≤5s)          (Qwen3-ASR)       (CT-Transformer)
                                                                                ↓
                                                                     [Optional] Alignment (ForcedAligner)
```

**CPU mode (OpenVINO):**

```
Audio File → ffmpeg convert (16kHz WAV) → VAD segmentation → Segment merge → ASR recognition → [Punctuation] → Output
                                          (FSMN-VAD          (≤5s)          (OpenVINO          (CT-Transformer
                                           ONNX)                              INT8)               ONNX)
                                                                ↓
                                              NumPy Mel extraction → audio_encoder
                                                                   → thinker_embeddings
                                                                   → decoder autoregressive decoding
                                                                   → BPE decode
```

**Real-time transcription (`WS /v2/asr/stream`):**

```
Client audio frames (PCM16) → online VAD chunking (200ms) → speech segmentation → in-memory offline decoding (shared ASR engine) → per-sentence final results
                                                            (silence-based splits / 12s long-sentence fallback)
```

Offline and real-time share the same model engines (VAD/ASR/punctuation); the real-time side is isolated from offline contention via session-level buffering and admission control (session count / decoding concurrency caps).

## Key Design Decisions

- **Engine pattern**: each model (ASR/VAD/punctuation/alignment) is wrapped in an independent engine; load failures degrade by importance (VAD/ASR failures abort startup, punctuation failure degrades to disabled).
- **v1/v2 route factories** keep task endpoints under both prefixes and register native synchronous transcription only in v2.
- **Task queue**: a single worker thread processes serially with a thread pool providing true timeouts; optional write-through persistence ([tasks.db](configuration_EN.md#offline-task-persistence-tasksdb)) — persistence failures never affect task execution.
- **Configuration chain**: a single startup-parameter schema drives argparse, config.yaml validation and the example file simultaneously, eliminating default-value drift (see the [configuration reference](configuration_EN.md)).
