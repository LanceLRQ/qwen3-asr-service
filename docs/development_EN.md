# Development Guide

[中文](development.md) | **English**

Start with [Contributing](../CONTRIBUTING.md#english) for AI-assisted work, test data and PR evidence. This guide covers the development environment, tests and release process. See [Architecture](architecture_EN.md) and [Configuration](configuration_EN.md) for the request flow and settings.

## Call the offline pipeline from Python

Run the [example](../asr-service/examples/offline.py) from `asr-service/` in the Python environment for your configuration. The default is direct transcription. Add `--task` to submit a task and wait. Press Ctrl+C while waiting to request cancellation.

```bash
python -m examples.offline short.wav --config config.yaml --language zh
python -m examples.offline meeting.wav --config config.yaml --task
```

Use one configuration per process. Call `open_offline` once to reuse the engines across files. Exiting the context releases resources. The caller chooses how to run each file regardless of its duration.

| Execution | Python | Native HTTP | On success |
|---|---|---|---|
| Direct | `service.transcribe` | [`POST /v2/asr/sync`](api/v2/transcription_EN.md#synchronous-transcription) | [Transcription result](api/v2/tasks_EN.md#result-structure) with no task record |
| Queued | `service.submit` | [`POST /v2/asr`](api/v2/transcription_EN.md#submit-asr-task) | Python returns the ID, HTTP returns an object containing `task_id`. Read `result` after completion. |

```python
from app.offline import open_offline

with open_offline(["--config", "config.yaml"]) as service:
    print(service.capabilities)
    result = service.transcribe("short.wav", language="zh", with_words=True)
    print(result["full_text"], result.get("warnings", []))

    task_id = service.submit("meeting.wav", language="zh-CN", diarize=True)
    print(service.tasks.get_task(task_id)["progress"])
    task = service.tasks.wait_done(task_id, timeout=60)
    if task is None:  # This example requests cancellation after one minute.
        service.tasks.cancel_task(task_id)
        task = service.tasks.wait_done(task_id, timeout=60)
    if task is not None:
        print(task["status"], task["result"], task["error"])
```

Direct calls need no HTTP service, task worker or task database. The first submission or access to `service.tasks` starts the task manager. Persistence follows `enable_task_store`. If another service process is using the task database, configure a separate `task_db_path` for this process to prevent startup cleanup from marking the other process's unfinished tasks as failed.

A `wait_done` timeout returns `None` and leaves the task running. `cancel_task` returns the previous state while in-flight inference may still be finishing. Keep the source file available until processing ends. The caller retains ownership on success, failure and cancellation.

Both methods take a file path followed by keyword arguments named after the [native form fields](api/v2/transcription_EN.md#submit-asr-task). `zh`, `zh-CN` and `Chinese` are equivalent. Omit `with_words`, `with_punc` or `diarize` to inherit defaults, or pass `True` or `False` to request a specific setting. `max_segment` takes an integer from 1 to 30. Both voiceprint thresholds range from 0 to 1. Check `warnings` for options that could not take effect.

Direct calls and queued tasks share one offline inference slot. When busy, `transcribe` raises `app.runtime.offline.OfflineBusy`. Use `submit` explicitly to queue work. In an event loop, move blocking calls to a worker thread and keep `service` open until the calls finish.

```python
import asyncio

async def transcribe_clip(service, path):
    return await asyncio.to_thread(service.transcribe, path, language="zh")
```

For a queued task, use `await asyncio.to_thread(service.tasks.wait_done, task_id, timeout=60)`. `transcribe` also accepts `progress_callback` and `cancelled` callbacks. Callers with custom engines can still use `ASRPipeline.run` (standard and remote) or `run_vllm_offline` (local vLLM). These are project-internal APIs.

An offline engine returns `ASRResult` for each input, carrying chunk identity, text, optional language, and optional `WordTime` entries in seconds from the start of that chunk. Convert vendor responses inside the engine. Declare offline, batch, word-time and incremental decoding capabilities explicitly. The pipeline converts to global seconds once; protocol adapters handle public units. For effective offline timestamps, query `GET /v2/capabilities` and read `word_timestamps`. In remote mode, `--remote-enable-align` loads a separate local aligner. Request `with_words=false` to skip alignment for a file.

The remote adapter reads top-level `language` and `words[].word/start/end`. It validates times in seconds relative to the submitted clip. A malformed list invalidates that chunk's words only. Choose the first valid language from structured metadata, the Qwen prefix and the request. Never infer units from numeric values.

Offline VAD `detect(path)` returns millisecond intervals. `create_session` shares the adapter's inference lock and gives each stream its own state. `feed` and `flush` emit millisecond boundaries. Call `close` to release the session. A punctuation adapter implements `restore(text)` and preserves spoken content. The speaker engine takes a 16 kHz mono waveform and windows in seconds via `embed_windows`. Cluster labels are selected with `label_for(start, end)` in seconds.

See the [architecture guide](architecture_EN.md) to choose an entry point and [API v2](api/v2_EN.md) for request and response fields.

### Offline options in Python

Place a Chinese recording named `call.wav` in `asr-service/` and [install the ITN dependencies](deployment_EN.md#optional-chinese-itn-experimental). Save the example as `transcribe_call.py` in the same directory and run `python transcribe_call.py` on a backend that supports hints. Both `transcribe()` and `submit()` accept the same options and take a list of strings for `hotwords`.

```python
from app.offline import open_offline

if __name__ == "__main__":
    with open_offline(["--enable-itn"]) as service:
        result = service.transcribe(
            "call.wav",
            language="zh",
            context="这是一段电力调度通话。",
            hotwords=["芦汀线", "差动保护"],
            with_itn=True,
        )
        for segment in result["segments"]:
            print(segment.get("display_text", segment["text"]))
        print(result.get("warnings", []))
```

[Check available options](api/v2/basics_EN.md#choosing-capabilities-by-mode) in `service.capabilities["features"]`. On OpenVINO or remote, omit `context` and `hotwords` to request normalized text alone. For hints alone, omit `--enable-itn` and `with_itn` and skip the ITN installation. `full_text` keeps the original transcript. Only segments changed by the [ITN rules](api/v2/transcription_EN.md#chinese-itn-rules) have `display_text`.

## Table of Contents

- [1. Dev environment](#1-dev-environment)
- [2. Dependency layers](#2-dependency-layers)
- [3. Running tests](#3-running-tests)
- [4. End-to-end smoke (E2E)](#4-end-to-end-smoke-e2e)
- [5. Key conventions](#5-key-conventions)
  - [5.1 Startup params: single schema](#51-startup-params-single-schema)
  - [5.2 Documentation](#52-documentation)
  - [5.3 Compatibility-layer extension](#53-compatibility-layer-extension)
  - [5.4 Realtime WebSocket](#54-realtime-websocket)
- [6. Running the service locally](#6-running-the-service-locally)
- [7. Commit conventions](#7-commit-conventions)
- [8. Release & image build](#8-release--image-build)

---

## 1. Dev environment

- Use **Python 3.12** for the development environment below. The Linux and Windows installers check for 3.12. See [deployment](deployment_EN.md#system-requirements) for the macOS installer.
- Recommended virtualenv:

```bash
cd asr-service
python3.12 -m venv venv
venv/bin/python -m pip install -r requirements.txt        # runtime
venv/bin/python -m pip install -r requirements-test.txt   # tests
```

> Models auto-download on first start (ModelScope/HuggingFace); see [Deployment](deployment_EN.md).

## 2. Dependency layers

| File | Purpose | In runtime image |
|------|------|----------------|
| `requirements-api.txt`, `requirements-api-cpu.txt`, `requirements-api-vllm.txt` | Standard, CPU and vLLM service dependencies without a Markdown requirement | Per engine |
| `requirements.txt`, `requirements-cpu.txt`, `requirements-vllm.txt` | Include the corresponding API list and add Markdown | Default bundled images |
| `requirements-web.txt` | Standalone UI with FastAPI, Uvicorn and Markdown only | Standalone UI image |
| `requirements-itn.txt` | Offline Chinese ITN rules and runtime, optional for source installs | Included in standard GPU and CPU images, disabled by default |
| `requirements-test.txt` | Unit tests (pytest stack + httpx) | ❌ CI/dev only |
| `scripts/e2e/requirements.txt` | E2E smoke isolated env (incl. official SDKs) | ❌ manual E2E only |

Add service dependencies to the corresponding API list and test-only dependencies to `requirements-test.txt`. The UI accesses business functions through public HTTP and WebSocket endpoints. The main service imports the UI mount only when enabled. See [UI deployment](webui_EN.md#deployment) for image targets and proxy setup.

## 3. Running tests

Run the [offline example](../asr-service/examples/offline.py) or [gateway client](../asr-service/examples/gateway.py) on the target host. For HTTP, compare the result with `GET /v2/capabilities`. Inspect `warnings` and check timings and speaker labels per segment.

```bash
cd asr-service
venv/bin/python -m pytest tests/unit -q              # all unit tests
venv/bin/python -m pytest tests/unit/api -q --no-cov # one dir, no coverage
venv/bin/python -m pytest tests/unit/api/test_compat_openai.py::test_json_default
```

Without `wetext`, pytest skips cases that use the Chinese ITN rules. To verify offline transcription enhancements, run these commands in your development environment from `asr-service/`. Check the `-rs` summary for any tests skipped because `wetext` is missing.

```bash
venv/bin/python -m pip install -r requirements-test.txt -r requirements-itn.txt
venv/bin/python -m pip check
venv/bin/python -m pytest -q -rs --no-cov tests/unit/pipeline/test_enhancements.py tests/unit/runtime/test_vllm_offline.py
```

**Unit-test conventions** (see `tests/conftest.py`):

- **Do not modify source**: verify only via mock / monkeypatch / dependency injection (`init_routes`/`init_compat` …).
- **No real models, no network, no long waits**: mock heavy model/network calls.
- HTTP routes use `make_client` (TestClient + injected fake TaskManager); tasks use `tm_factory`; audio uses `make_wav` (silent WAV).
- When you change `ARG_SPECS` (startup params), sync the `LEGACY_DEFAULTS` snapshot in `tests/unit/utils/test_arg_schema.py`.

> Tests go through `TestClient` (direct ASGI), not the real uvicorn HTTP/WS stack — so green unit tests don't guarantee real sockets work (see the proxy gotcha in §6). Validate the real path with the E2E in §4.

### Fixed corpus regression

Run **Quick** for daily checks and **Benchmark** before release. The [contribution guide](../CONTRIBUTING.md#run-and-compare) covers the data, cache, prerequisites and comparison reports. Retain the [engineering regression](baselines/README.md#当前分支回归) for interface parity and fault injection. Run these commands from the repository root.

```bash
asr-service/venv/bin/python -B -m unittest discover -s docs/baselines/corpus -v
asr-service/venv/bin/python docs/baselines/corpus/run.py quick --prepare-only
```

Preparation only validates the inputs. For inference, use [the standard GPU wrapper or a running v2 service](baselines/README.md#固定语料回归). Compare each backend against its own passing baseline. Check `warnings` and skipped cases even when the command succeeds.

## 4. End-to-end smoke (E2E)

`scripts/e2e/` provides an isolated-venv one-shot smoke that drives a running service with real clients, validating `/compat/*` against upstream SDK/protocol contracts (the "actual SDK fields/encoding, WS handshake" that unit mocks can't cover).

```bash
cd asr-service/scripts/e2e
./run.sh                                              # one-shot mock test (no real model)
./run.sh --base-url http://127.0.0.1:8765 --api-key sk-xxx   # test a real service
./run.sh --list                                       # list all checks
```

- First run auto-creates `.venv` (gitignored) and installs `requirements.txt`.
- By default starts a **mock service** (`mock_server.py`: reuses project compat code + fixed results, no real model), validating endpoint routing / SDK field alignment / WS handshake / SSE / error codes / DashScope download path; transcript text is a fixed mock value.
- Offline uses official SDKs (openai / dashscope), realtime uses raw WebSocket. See [scripts/e2e/README.md](../asr-service/scripts/e2e/README.md).

## 5. Key conventions

### 5.1 Startup params: single schema

All startup params are defined **once** in `ARG_SPECS` (`app/utils/arg_schema.py`), driving argparse, config-file validation and `config.example.yaml` together (no drift across CLI / file / example). To add a param:

1. Add an `ArgSpec` to `ARG_SPECS` (with a `group`, don't leave the default "其他/Other").
2. Read parameters used only during assembly, such as `enable_itn`, directly from the merged `args`. For shared runtime settings, declare defaults in `app/config.py` and assign `cfg.*` in `app/utils/config_file.py:apply_runtime_config`.
3. Add a commented example to `config.example.yaml`.
4. Sync `LEGACY_DEFAULTS` in `tests/unit/utils/test_arg_schema.py`.

> argparse uses `default=SUPPRESS` everywhere; real defaults live in the schema — this is the basis of override precedence (defaults < env < config file < CLI).

### 5.2 Documentation

- Pair public pages in `docs/` with an English `_EN.md` file. Keep `CONTRIBUTING.md` at the repository root in one file, English first and Chinese second.
- Help scans both READMEs and Markdown directly under `docs`, `docs/api`, `docs/api/v2` and `docs/api/compat`. Set navigation order and short titles in `_NAV_ORDER` and `_NAV_TITLES` in `app/web/docs_site.py`. Include bundled media in `docker/Dockerfile.web`.
- The home page reads the agent prompt from the localized README and the full skill from `skills/qwen3-asr-service/SKILL.md` at the repository root. Keep the URL and prompt in separate `text` code blocks. `/web-ui/skill.zip` exports only `SKILL.md`, `scripts/asr.py`, `references/usage.md` and `references/usage_EN.md`. All four WebUI-capable images copy them explicitly. After client changes, run `python3 -ISB -m unittest discover -s skills/qwen3-asr-service/tests -v` from the repository root. Tests use loopback endpoints and synthetic audio. Multi-track and video tests require FFmpeg and FFprobe.

### 5.3 Compatibility-layer extension

The OpenAI / DashScope compat layer lives in `app/api/compat/` (public contract in [Compatibility APIs](api/compat_EN.md)):

| Module | Responsibility |
|------|------|
| `mappers.py` | result/final ↔ upstream formats (**pure functions**, main unit-test target; mind the sec/ms unit red line) |
| `errors.py` | OpenAI / DashScope error envelopes, dispatched by **exception type** (doesn't pollute v2's `{detail}`) |
| `openai_routes.py` / `dashscope_routes.py` | HTTP controllers + router factories |
| `openai_ws_routes.py` / `dashscope_ws_routes.py` | realtime adapters (see §5.4) |
| `fetch.py` | DashScope file_urls server-side download (SSRF guard, `trust_env=False` to prevent proxy bypass) |
| `__init__.py` | `init_compat` dependency injection |

Conventions: **reuse first** (auth via `routes.api_key_matches`, upload via `ALLOWED_EXTENSIONS`/`UPLOAD_CHUNK_SIZE`, offline via `TaskManager`); put mapping logic in pure functions for unit tests; **honestly degrade** unsupported upstream capabilities (ignore+log / 501 / placeholder with a doc note) — never silently fake.

### 5.4 Realtime WebSocket

Realtime compat reuses the shared skeleton `app/api/compat/ws_bridge.py` (`run_compat_ws`): auth / acquire admission / decoupled receive-consume / frame-size·backlog caps / session timeout / connection reuse / release are centralized; protocol differences go into a **per-connection adapter** (duck interface: `on_open`/`classify`/`on_configured`/`translate_finals`/`translate_error`/`on_finish` + `reusable`). Adding a new upstream realtime protocol = one adapter + router factory, leaving the skeleton untouched; v2's `ws_routes.py` is a stable endpoint and is **not modified**.

## 6. Running the service locally

Set `ASR_API_KEY` to a temporary test key in your shell before starting the server.

```bash
cd asr-service
venv/bin/python -m app.main --host 127.0.0.1 --web --enable-stream \
  --enable-openai-api --enable-dashscope-api --api-key "$ASR_API_KEY"
```

- `--web` mounts `/web-ui`, `/web-ui/stream`, `/web-ui/speakers` and `/web-ui/docs`.
- For compatibility WebSockets, enable streaming in standard mode. vLLM mounts them with the compatibility switches. Use `--compat-fetch-allow-private` only for isolated tests where DashScope must fetch a file from a private address.

> ⚠️ **HTTP proxy gotcha**: if the environment sets `http_proxy`/`all_proxy`, clients reaching `127.0.0.1` get intercepted by the proxy (shows up as 503 / WebSocket handshake failure). When connecting to a local service, bypass it: `export NO_PROXY=127.0.0.1,localhost` (the E2E tool does this automatically).

## 7. Commit conventions

- Branch off the default branch for feature work; use Conventional Commits prefixes (`feat`/`fix`/`test`/`docs`…), Chinese body.
- Run `git add` and `git commit` **separately** (avoid index.lock).
- Run relevant unit tests before committing; when changing a public contract, update `docs/api/` docs and the doc-center registration.

## 8. Release & image build

UI versions live in `asr-service/app/web/version.py`. Update `WEB_UI_VERSION` for a UI release. After asset changes, refresh the 16-character `ASSET_VERSION` digest from the repository root and run static checks. Node.js is for development only. Browser and image verification are separate. See [UI checks](../asr-service/tests/webui/README.md) and [Upgrade and rollback](webui_EN.md#upgrade-and-rollback).

```bash
npm ci --ignore-scripts --prefix asr-service/tests/webui
npm run stamp --prefix asr-service/tests/webui
npm run check --prefix asr-service/tests/webui
```

Image publishing is automated via GitHub Actions: pushing a `vX.Y.Z` git tag triggers `.github/workflows/docker-publish.yml`, which builds and pushes three variants to Docker Hub in parallel.

```bash
git tag v2.0.1
git push origin v2.0.1
# → lancelrq/qwen3-asr-service:2.0.1 / 2.0.1-cpu / 2.0.1-vllm + matching latest tags
```

| Variant | Dockerfile | Platform | Tags produced |
|---------|-----------|----------|---------------|
| GPU | `docker/Dockerfile` | linux/amd64 | `X.Y.Z` + `latest` |
| CPU | `docker/Dockerfile.cpu` | linux/amd64, linux/arm64 | `X.Y.Z-cpu` + `latest-cpu` |
| vLLM | `docker/Dockerfile.vllm` | linux/amd64 | `X.Y.Z-vllm` + `latest-vllm` |

- CI strips the leading `v` from the Git tag and passes the version to the image with `--build-arg APP_VERSION`. `main.py` reads this value for `info.version` in `/openapi.json`. Local image builds default to `dev`. Running from source defaults to `2.5.1`.
- **First-release prerequisite**: configure `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` (a Docker Hub Access Token with Read & Write) under repo **Settings → Secrets and variables → Actions**, otherwise the login step fails.
- **Local manual build**: `bash docker/build.sh` still builds a single variant interactively (now also injects `APP_VERSION`); CI has no GPU, so runtime verification of the GPU image requires a local machine with a card.
