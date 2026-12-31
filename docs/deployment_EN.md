# Qwen3-ASR Service Deployment Guide

[中文](deployment.md) | **English**

For the shortest path, [run a bundled CPU container](../README.md#install-the-bundled-service) or hand the [Agent Skill](../skills/qwen3-asr-service/SKILL.md) to your agent. For an existing server, [deploy only the UI](webui_EN.md#standalone-ui) or use the [HTTP API](api/v2_EN.md).

## Three operation modes

| `--serve-mode` | Recognition | Live text | File word timings |
| --- | --- | --- | --- |
| `standard` | Local CUDA or OpenVINO on CPU | Whole utterances with `--enable-stream` | CUDA with alignment. Local CPU returns sentence times |
| `vllm` | Local CUDA, dedicated image | Incremental by default | Optional vLLM aligner |
| `remote` | HTTP model service, local segmentation | Whole utterances with `--enable-stream`. Add a streaming upstream for partials | Upstream word times or gateway alignment |

Choose a mode before choosing a web layout. All three can run with the UI or with `--no-web`. Consult [the architecture diagrams](architecture_EN.md) and [feature matrix](api/v2/basics_EN.md#choosing-capabilities-by-mode). Model changes take effect on startup. Request options use what the service has loaded.

## Table of Contents

- [System Requirements](#system-requirements)
  - [Experimental offline options](#experimental-offline-options)
  - [Optional Chinese ITN](#optional-chinese-itn-experimental)
- [Linux Deployment](#linux-deployment)
- [Windows Deployment (Python Embeddable)](#windows-deployment-python-embeddable)
- [Enable API Authentication](#enable-api-authentication)
- [Docker Deployment](#docker-deployment)
- [Interactive Management Script](#interactive-management-script)
- [Verify the Service](#verify-the-service)
- [Three Operation Modes](#three-operation-modes)
- [CPU Mode Details](#cpu-mode-details)
- [Web UI](#web-ui)
- [Graceful Shutdown](#graceful-shutdown)

---

## System Requirements

Docker builds include their own Python and FFmpeg dependencies. A standalone web host needs neither inference packages nor FFmpeg. For a source install, the Linux setup script checks for Python 3.12 and the macOS script checks for 3.10 or Homebrew 3.12. Install FFmpeg on the recognition host. CUDA deployments need a compatible NVIDIA GPU and driver. GPU containers also need NVIDIA container support.

```bash
# Install ffmpeg (Ubuntu/Debian)
apt install ffmpeg

# Verify GPU environment (optional)
nvidia-smi
```

### Experimental offline options

Context and hotwords guide recognition and work without ITN. Chinese inverse text normalization (ITN) runs after recognition and is off by default. Use any option independently. The table describes images built from this source. Check [`GET /v2/capabilities`](api/v2/basics_EN.md#choosing-capabilities-by-mode) for the options available on your server.

| Mode | Context (`context`) | Hotwords (`hotwords`) | Chinese ITN | ITN included in image |
| --- | --- | --- | --- | --- |
| Standard GPU (Qwen Transformers) | Yes | Yes | Optional | Yes |
| Standard CPU (OpenVINO) | No | No | Optional | Yes |
| Offline vLLM | Yes | Yes | Optional | No |
| Offline remote | No | No | Optional on the gateway | Depends on the gateway image |
| Real-time transcription | No | No | No | — |

### Optional Chinese ITN (experimental)

Standard transcription, context and hotwords work without the ITN dependencies. The service leaves wetext unloaded by default. If your image includes the dependencies, start at step 2.

1. **Install the dependencies.** From `asr-service/`, run `bash setup.sh --with-itn` for a new source installation, `bash setup.sh --vllm --with-itn` for the separate vLLM environment, or `.\setup.ps1 -WithITN` on Windows. For an existing environment, use the service interpreter to run `python -m pip install -r requirements-itn.txt` followed by `python -m pip check`. The PowerShell script uses the selected portable installation directory.
2. **Enable ITN on the server.** Set `enable_itn: true` in the active `config.yaml` and restart, or pass `--enable-itn` at startup. Check that `GET /v2/capabilities` reports `wetext` for `features.itn.auxiliary`. Transcription still works if dependencies are missing or the self-test fails.
3. **Request normalized text.** Select Chinese and check ITN in the WebUI, or send both `language=zh` and `with_itn=true` in the [offline request](api/v2/transcription_EN.md#chinese-itn-rules). Installing the dependencies or enabling ITN on the server leaves existing requests unchanged.

For offline installations, prepare wheels for your OS, architecture and Python version. The rules ship with wetext. To add ITN to a vLLM image, use the service interpreter in a derived image to install the dependencies in `/app/requirements-itn.txt`. The standalone WebUI needs no extra packages. ITN runs on the ASR server.

### GPU Mode PyTorch Version Requirements

For standard mode, follow [requirements-api.txt](../asr-service/requirements-api.txt). It pins torch and torchaudio to 2.6.0 and torchvision to 0.21.0. Check the selected interpreter and installed versions with `python -m pip check`. Use a separate vLLM environment with its own dependency set.

## Linux Deployment

### 1. Initialize Environment

```bash
cd asr-service
bash setup.sh
```

### 2. Start the Service

```bash
# Default mode (first startup creates config.yaml from the template, which selects 0.6b)
bash start.sh

# GPU full-featured mode (1.7B model + alignment)
bash start.sh --model-size 1.7b --enable-align

# GPU lightweight mode (0.6B model, no alignment)
bash start.sh --model-size 0.6b --no-align

# CPU mode (OpenVINO INT8 inference, no GPU required)
bash start.sh --device cpu --model-size 0.6b

# CPU mode + 1.7B model (higher accuracy, requires more memory)
bash start.sh --device cpu --model-size 1.7b

# Custom VAD segment merge duration (default 5 seconds)
bash start.sh --max-segment 15

# Specify model download source (modelscope recommended in China, huggingface overseas)
bash start.sh --model-source modelscope
bash start.sh --model-source huggingface
```

The service listens on `http://127.0.0.1:8765` by default (localhost only). For LAN access:

```bash
bash start.sh --host 0.0.0.0
bash start.sh --host 0.0.0.0 --port 9000
```

> Startup parameters can also be managed in `config.yaml` (auto-generated on first startup). Full parameter table and priority rules: see the [configuration reference](configuration_EN.md).

## Windows Deployment (Python Embeddable)

Windows can use the Python Embeddable Package for standalone portable deployment:

1. Download the [Python 3.12 Embeddable Package](https://www.python.org/downloads/windows/) and place it in the `bin/` directory
2. Download [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) and place `ffmpeg.exe` in the `bin/` directory
3. Run the initialization script (PowerShell):
   ```powershell
   cd asr-service
   .\setup.ps1
   ```
4. Start the service:
   ```powershell
   .\start.ps1 --device cuda --model-size 0.6b --host 0.0.0.0
   ```

> 💡 The PowerShell scripts (`.ps1`) are recommended. The same-named `.bat` files (`setup.bat` / `start.bat`) are kept only for legacy cmd compatibility and are not guaranteed to run on newer setups — switch to `.ps1` if you hit issues. If the first `.ps1` run is blocked by execution policy, use `powershell -ExecutionPolicy Bypass -File .\setup.ps1`.

## Enable API Authentication

When an API key is configured, send a Bearer token on protected requests such as task submission, history and policy. `GET /v2/health` and `GET /v2/capabilities` are public. The voiceprint library requires a configured key. For [WebSocket authentication](api/v2/transcription_EN.md#authentication) follow the selected protocol.

Use an existing secret in `ASR_API_KEY`. The order from highest priority to lowest is CLI, YAML, supported environment variables, then defaults. The new template inherits the key from the environment. In older files, remove or comment out `api_key: ""` to avoid disabling authentication. Docker needs `-e ASR_API_KEY` before the image name. The GPU and vLLM Compose examples require enabling environment forwarding explicitly.

After setup, request `/v2/policy` without a key and expect 401, then repeat with the header below and expect 200. An anonymous 200 means the route is public. Check `task_history.policy` on older servers first.

```bash
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/v2/policy
curl -fsS -H "Authorization: Bearer $ASR_API_KEY" http://127.0.0.1:8765/v2/policy
```

## Docker Deployment

Run these commands from the repository root. Choose a [published image](https://hub.docker.com/r/lancelrq/qwen3-asr-service/tags) with the required endpoints and pin the version or digest. To build locally, choose the corresponding command below.

| Target | Release tag | Source build |
| --- | --- | --- |
| Standard NVIDIA GPU, amd64 | `latest` or `X.Y.Z` | `docker build -f docker/Dockerfile -t qwen-asr:gpu .` |
| Standard CPU or remote gateway, amd64 and arm64 | `latest-cpu` or `X.Y.Z-cpu` | `docker build -f docker/Dockerfile.cpu -t qwen-asr:cpu .` |
| Local vLLM, NVIDIA GPU, amd64 | `latest-vllm` or `X.Y.Z-vllm` | `docker build -f docker/Dockerfile.vllm -t qwen-asr:vllm .` |
| CPU API without web files | Build locally | `docker build -f docker/Dockerfile.cpu --target api -t qwen-asr:api .` |
| Standalone web host | Build locally | `docker build -f docker/Dockerfile.web -t qwen-asr:web .` |

### Using Pre-built Images

```bash
docker run -d --gpus all --name qwen-asr -p 127.0.0.1:8765:8765 \
  -v qwen-models:/app/models -v qwen-data:/app/data \
  lancelrq/qwen3-asr-service:latest \
  --no-config --model-size 0.6b --web --enable-stream --enable-task-store
```

The example uses `--no-config`, so it skips `config.yaml`. To enable Chinese ITN, choose an image that includes the feature and its dependencies and append `--enable-itn` after `--enable-task-store`. Recreate an existing container with the new arguments and the same volumes. With the Compose files below, set `enable_itn: true` in the mounted `asr-service/config.yaml` and restart the service.

For a local build substitute `qwen-asr:gpu` for the image name. For a CPU host, omit `--gpus all` and use `qwen-asr:cpu` or `lancelrq/qwen3-asr-service:latest-cpu`. Both CPU architectures use the same tag. `/app/models` keeps weights and `/app/data` keeps task and voiceprint databases across container replacement. Mount `/app/logs` for file logs. Named volumes do not back up your data. See the [UI-only and API-only recipes](webui_EN.md#deployment).

### Using docker-compose

The supplied files mount `asr-service/config.yaml`. Prepare it as a **regular file** before the first start. If an earlier bind created a directory there, inspect and resolve it before retrying. Review the configuration and choose only one variant. This CPU example preserves an existing file and binds the published port to loopback.

```bash
[ -e asr-service/config.yaml ] || cp -n asr-service/config.example.yaml asr-service/config.yaml
export ASR_CPU_BIND=127.0.0.1:8765
docker compose -f docker/docker-compose.cpu.yml config --quiet
docker compose -f docker/docker-compose.cpu.yml up -d
```

For a locally built CPU image, export `ASR_CPU_IMAGE=qwen-asr:cpu` before `up`. The GPU file `docker/docker-compose.yml` publishes port 8765 and `docker/docker-compose.vllm.yml` publishes 8766 on all interfaces. Limit exposure and set authentication before starting. If running multiple instances, isolate their writable data directories and ports. To stop this CPU project, run `docker compose -f docker/docker-compose.cpu.yml down`.

### CPU gateway with an independent file transcription server

![The gateway handles file segmentation and calls a separate recognizer](images/gateway-en.svg)

Build from a clean checkout at the repository root. Start a server exposing `GET /v1/models` and `POST /v1/audio/transcriptions` with alias `qwen3-asr`. This example assumes an upstream listening on a host address reachable from the container, pre-staged FSMN weights and exported gateway and upstream keys (`ASR_API_KEY` and `ASR_REMOTE_API_KEY`). For another machine, use its reachable URL including `/v1`. On a shared Compose network, use the upstream service name. Loopback inside the gateway points to the gateway itself.

```bash
rev=$(git rev-parse --short=10 HEAD)
export ASR_CPU_IMAGE="qwen-gateway:$rev-cpu" ASR_CPU_BIND=127.0.0.1:8765
docker build -f docker/Dockerfile.cpu --build-arg APP_VERSION="dev-$rev" -t "$ASR_CPU_IMAGE" .
run=$(mktemp -d)
mkdir -p "$run/docker" "$run/asr-service/models/vad"
cp docker/docker-compose.cpu.yml "$run/docker/"
cp asr-service/config.remote.example.yaml "$run/asr-service/config.yaml"
cp -a asr-service/models/vad/fsmn "$run/asr-service/models/vad/"
export ASR_REMOTE_BASE_URL=http://host.docker.internal:18764/v1 MODEL_SOURCE=manual
: "${ASR_API_KEY:?}" "${ASR_REMOTE_API_KEY:?}"
compose="$run/docker/docker-compose.cpu.yml"
docker compose -p qwen-gateway -f "$compose" up -d --no-build --pull never
docker compose -p qwen-gateway -f "$compose" logs --tail=20
curl -fsS --retry 60 --retry-delay 1 --retry-all-errors http://127.0.0.1:8765/v2/health
curl -fsS http://127.0.0.1:8765/
curl -fsS http://127.0.0.1:8765/v2/capabilities
```

The example uses a temporary directory for `run`. Use a persistent directory for configuration, models, logs and data on a long-running server. Check for `device=cpu`, `asr_backend=remote` and `stream.backend=vad-offline`, then try [the three clients](api/v2/transcription_EN.md) with a speech sample. Keep `ASR_CPU_IMAGE` set for local builds. Otherwise Compose uses `latest-cpu`.

| Feature | Packages in the CPU image | Weights under the gateway models directory |
|---|---|---|
| File and whole-utterance ASR | httpx, FunASR, CPU torch and torchaudio, FFmpeg | `vad/fsmn` from `iic/speech_fsmn_vad_zh-cn-16k-common-pytorch` |
| Offline word alignment | Qwen3ForcedAligner from qwen-asr 0.0.6 | `align/0.6b` from `Qwen/Qwen3-ForcedAligner-0.6B`, set `remote_enable_align: true` |
| Offline diarization | CAM++, SciPy, scikit-learn | `speaker/campplus` from `iic/speech_campplus_sv_zh-cn_16k-common`, set `enable_speaker: true` |

Mount only the required auxiliary weights. The gateway needs neither local ASR weights nor a GPU. Leave `model_source` out of the config to honor `MODEL_SOURCE=manual` and prevent downloads. Recreate the container after changing flags. Check `features`, actual `segments` and `warnings`. Missing alignment weights allow transcription with a `with_words` warning when requested. Check the URL, alias, listening address and both keys if discovery fails at startup. After startup an upstream authentication or connection failure produces HTTP 502 for sync calls and a `failed` task for queued calls.

#### Upgrade from v2.4.2 and roll back

1. Record the old image ID, configuration, mounts and environment sources. Stop the old container and back up the entire configuration and data directories, including SQLite sidecars, voiceprint templates and custom paths. Retain the original models and Compose file.
2. Check the old OpenVINO configuration with the new image on a data copy. Switch a separate copy to the remote configuration above. Preserve authentication, task persistence and retention. Voiceprint users also need the original CAM++ weights, `enable_speaker`, `enable_speaker_db` and enrollment policy. Disable automatic enrollment without consent.
3. Submit `POST /v1/asr` with the old client and check `GET /v1/asr/{task_id}`, `/v2/tasks?history=true` and `/v2/speakers`. After restart query both tasks and verify a match with an authorized sample. To roll back, stop the gateway, archive new data separately and restore the original image, original configuration and pre-upgrade snapshot. That snapshot excludes later writes. Keep the remote configuration separate from the old service.

### Whole-utterance remote streaming

To enable whole-utterance realtime on the same remote deployment, add `--enable-stream` and the client’s compatibility flag (`--enable-openai-api` or `--enable-dashscope-api`). Local VAD segments the audio before each upstream transcription. Send the protocol’s stop signal to receive the last utterance.

The whole-utterance remote backend provides word alignment and speaker labels for files only. Check `stream` in `GET /v2/capabilities` for live features. See [native streaming](api/v2/transcription_EN.md#real-time-transcription) and [compatibility APIs](api/compat_EN.md).

### Remote incremental streaming

Run `qwen-asr-demo-streaming --host 127.0.0.1 --port 8000` in the upstream Qwen ASR environment. On the gateway, keep the offline API base and model configured and add `--enable-stream --remote-stream-url http://127.0.0.1:8000`. Use an address reachable from the gateway when deploying on separate hosts. Supply the demo origin without an API path. Each demo instance serves one active realtime session across the native and compatibility endpoints. Dedicate one demo instance to one gateway process.

The incoming Qwen WebSocket (`/compat/dashscope/api-ws/v1/realtime`) and the upstream HTTP demo (`/api/start`, `/api/chunk`, `/api/finish`) serve different roles. The demo uses automatic language detection. Keep it on a trusted network. See the [DashScope guide](api/compat/dashscope_EN.md).

| Remote gateway settings | `stream.backend` | Behavior |
|---|---|---|
| Streaming disabled, with or without a demo URL | `null` | Offline requests use `remote_base_url`. |
| Streaming enabled, demo URL omitted | `vad-offline` | One final per VAD segment. |
| Streaming enabled, demo URL supplied | `remote-qwen-streaming` | Native partials followed by a final. `partial_results=true`, `max_sessions=1`. No live word times or speaker labels. |

Enable the protocols you use. Check `compat.realtime_protocols`, `compat.realtime_partial` and `stream.language_hint` in `GET /v2/capabilities`. The demo refuses a second concurrent connection. Close the current session before reconnecting. File transcription continues to use the separate offline upstream.

The first partial can arrive after the end of an utterance on a cold start. Warm up the demo with a speech sample and wait for `session.closed` before starting a live session.

### vLLM Native Streaming Image (standalone)

Use the standalone CUDA image for incremental text and the same offline `/v2/asr` interface. Streaming is always on. Check the [vLLM configuration](configuration_EN.md#vllm-native-streaming-mode) for differences in segmentation, punctuation and speaker support.

```bash
# Check config and data mounts first. This publishes host port 8766.
docker compose -f docker/docker-compose.vllm.yml up -d

# Stop
docker compose -f docker/docker-compose.vllm.yml down

# Build the vLLM image locally (build.sh option 4)
bash docker/build.sh   # choose "4) vLLM"
```

The server runs one worker and vLLM runs its EngineCore in a separate process. For a source install use `venv-vllm/bin/python -m app.main --serve-mode vllm` inside `asr-service/`.

| Resource | Configuration and checks |
| --- | --- |
| Recognition | Mount `models/asr/0.6b` or `models/asr/1.7b`. Silero VAD checks for speech |
| Offline word times | `--vllm-enable-align` is on by default. The aligner uses `models/align/0.6b`. Check `word_timestamps` and the returned segments |
| Offline speakers | `--enable-speaker` uses CAM++ from `models/speaker/campplus`. For identity matching also configure authentication and `--enable-speaker-db` |
| Compatibility | `--enable-openai-api` or `--enable-dashscope-api` also mounts the corresponding realtime routes. See [supported events](api/compat_EN.md) |

**Long recordings and VRAM.** The aligner runs in the main process, outside the `--gpu-memory-utilization` budget. `--vllm-infer-batch-size` defaults to 4 chunks. Setting it to `-1` processes all chunks together. If alignment runs out of memory, first try `1`, move the aligner to CPU with `--vllm-align-device cpu`, or lower the EngineCore budget. Use `--no-vllm-align` if you can omit word timings.

#### vLLM Startup Logs (expected, not failures)

On startup/shutdown the vLLM service prints two lines that look like errors but are **harmless** — safe to ignore:

1. **`ERROR … repo_utils.py … Error retrieving safetensors: Repo id must be in the form …` (retries twice)**
   While inferring the model dtype, vLLM has an upstream quirk for **local model directories**: instead of detecting the local path first, it passes the absolute path to the HF Hub as a repo id, which the repo-id format validator rejects. The exception is caught internally and the dtype falls back to the model config, so the **model still loads as bfloat16** — no impact on functionality or VRAM. `HF_HUB_OFFLINE=1` does not suppress this line (the format check runs before the offline check). Ignore it.

2. **On exit (`Ctrl+C` / `docker stop`): `Engine core proc EngineCore_DP0 died unexpectedly`**
   vLLM keeps the CUDA context in a separate `EngineCore` subprocess; on shutdown it exits together with the main process, and the client's monitor thread prints this line — a **normal shutdown event**, not a crash.

**To confirm the service is actually ready**, rely on these two signals (not on the presence/absence of the ERROR above):

```
INFO: Application startup complete.
INFO: Uvicorn running on http://<host>:<port>
```

```bash
curl -fsS http://127.0.0.1:8766/v2/health   # Host port of the vLLM Compose service above
# curl -fsS http://127.0.0.1:8765/v2/health   # Use this for a direct launch on the default port
```

Verify both `status` = `ready` and `mode` = `vllm`. If standard is also running, port 8765 may show a ready response from that service instead.

> Model loading (torch.compile + weights) takes tens of seconds; wait for `Uvicorn running` before judging — don't mistake the loading phase for a failure. For local (non-container) runs, if VRAM doesn't drop after `Ctrl+C`, an `EngineCore` subprocess lingers — clear it with `pkill -KILL -f EngineCore` (container deployments reap it automatically via PID 1).

### Build Image Locally

```bash
bash docker/build.sh
```

## Interactive Management Script

The project provides interactive management scripts in the repository root for unified management of both Docker and local venv environments:

```bash
# Linux / macOS
bash manage.sh

# Windows
.\manage.ps1
```

Management script features:

- **Docker Compose start (config.yaml-driven, recommended)**: on first use, auto-generates `config.yaml` from `config.example.yaml`; edit the config then start/stop/restart the container, view logs, switch GPU/CPU/**vLLM** compose
- Docker management (pull images in GPU/CPU/**vLLM** variants, build images, parameter-wizard start/stop containers, view logs)
- Virtual environment management (install/uninstall/view info for both standard `venv` and **vLLM `venv-vllm`**)
- Start service (interactive parameter configuration including **`serve-mode` standard/vllm**; vLLM auto-uses the venv-vllm env / `-vllm` image; config saving supported)

## Verify the Service

From the repository root, check capabilities and send the bundled synthetic dialogue only to an authorized ASR endpoint. Change the host port for vLLM Compose. Provide `ASR_API_KEY` if required.

```bash
base=${ASR_URL:-http://127.0.0.1:8765}
auth=()
if [[ -n ${ASR_API_KEY:-} ]]; then
  auth=(-H "Authorization: Bearer $ASR_API_KEY")
fi
curl -fsS "$base/v2/health"
curl -fsS "$base/v2/capabilities"
curl -fsS "${auth[@]}" "$base/v2/asr/sync" \
  -F file=@asr-service/app/web/assets/example/review.wav -F language=en
```

| Check | Pass condition |
| --- | --- |
| Readiness | `status=ready`. Check `mode`, `device` and `asr_backend`. A CPU gateway should say `remote` for its ASR backend |
| Capabilities | Confirm offline and `stream` fields separately. Check `compat` if using adapters |
| Actual audio | The sample has nonempty `full_text` and timed `segments`. Check `warnings` before relying on word or speaker output |
| UI and history | `/web-ui` loads if enabled. After consenting to create a test task, reopen it by ID at `/web-ui/tasks`. Test the end of a live session separately |

See [health and capabilities](api/v2/basics_EN.md). When `model_size` is omitted, standard chooses 1.7b at 6 GB VRAM or more and 0.6b otherwise. Local alignment is disabled on CPU or below 4 GB VRAM.

## CPU Mode Details

This section covers local standard mode. See the CPU gateway section above for remote transcription and optional alignment.

- **Precision.** The model files below are quantized. On ARM64 the runtime also requests FP32 inference precision from OpenVINO
- **Pure NumPy Preprocessing**: Mel feature extraction and BPE decoding fully implemented in NumPy, no torch/transformers dependency for inference
- **Initial Compilation Time**: OpenVINO model compilation takes ~10-30 seconds, executed only once at startup
- **Auto Model Download**: Automatically downloads OpenVINO format models from HuggingFace on first startup

OpenVINO models used in CPU mode:

| Model Size | HuggingFace Repository | Quantization |
|-----------|----------------------|--------------|
| 0.6B | `dseditor/Qwen3-ASR-0.6B-INT8_ASYM-OpenVINO` | INT8 Asymmetric |
| 1.7B | `dseditor/Qwen3-ASR-1.7B-INT8_OpenVINO` | INT8 |

## Web UI

| Deployment | Startup and access |
| --- | --- |
| [API only](webui_EN.md#api-only) | `--no-web` disables the UI. Building the CPU image with `--target api` also omits UI files and Markdown |
| [Bundled UI](webui_EN.md#bundled-ui) | Use `--web` or `web: true` and open `http://<host>:<port>/web-ui` |
| [Standalone UI](webui_EN.md#standalone-ui) | Start the web host with `requirements-web.txt` or `docker/Dockerfile.web`. A [same-origin proxy](webui_EN.md#same-origin-proxy) connects to an existing service and allows [independent upgrade and rollback](webui_EN.md#upgrade-and-rollback) |

Vue 3, Naive UI and the sample are bundled. Runtime needs no Node.js. Use `/web-ui` to [preview, submit and edit](webui_EN.md#first-transcription), `/web-ui/tasks` to reopen tasks, `/web-ui/stream` to record or stream files, `/web-ui/speakers` to manage voiceprints and `/web-ui/docs` for offline bilingual help. Only enhanced decoding downloads ffmpeg-wasm from the public internet.

> The service also ships Swagger UI, an interactive API playground at `http://<host>:<port>/docs` (auto-generated by FastAPI, independent of the `--web` switch). Note: this link only works while the service is running (it won't navigate when reading this document on GitHub), and the Swagger page loads its static assets from a public CDN, so it won't render in offline environments.

## Graceful Shutdown

The service supports `Ctrl+C` for graceful shutdown. Upon pressing:

1. Stops accepting new requests
2. Cancels in-progress ASR tasks (stops immediately after the current chunk completes)
3. Shuts down worker threads and thread pool
4. Cleans up temporary files
