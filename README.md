<div align="center" markdown="1">

# Qwen3-ASR Service

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg?style=flat-square)](LICENSE) [![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg?style=flat-square&logo=python&logoColor=white)](https://www.python.org/) [![GitHub stars](https://img.shields.io/github/stars/LanceLRQ/qwen3-asr-service?style=flat-square&logo=github)](https://github.com/LanceLRQ/qwen3-asr-service/stargazers) [![Docker Pulls](https://img.shields.io/docker/pulls/lancelrq/qwen3-asr-service?style=flat-square&logo=docker)](https://hub.docker.com/r/lancelrq/qwen3-asr-service) [![Docker Image Size](https://img.shields.io/docker/image-size/lancelrq/qwen3-asr-service/latest?style=flat-square&logo=docker)](https://hub.docker.com/r/lancelrq/qwen3-asr-service) [![Docker Build](https://img.shields.io/github/actions/workflow/status/LanceLRQ/qwen3-asr-service/docker-publish.yml?style=flat-square&logo=githubactions&logoColor=white&label=Docker%20Build)](https://github.com/LanceLRQ/qwen3-asr-service/actions/workflows/docker-publish.yml) [![Powered by Qwen3-ASR](https://img.shields.io/badge/Powered%20by-Qwen3--ASR-ff6a00?style=flat-square)](https://github.com/QwenLM)

[中文](README_zh.md) | **English**

Transcribe interviews, meetings and long recordings into timed text and subtitles. Review the recording by speaker in the browser or integrate through HTTP, WebSocket or Python. Run the recognizer on a local CPU, an NVIDIA GPU or a separate model server.

[Quick start](#quick-start) · [Use an AI agent](#use-an-ai-agent) · [Screenshots](#preview) · [Architecture diagrams](docs/architecture_EN.md) · [API v2](docs/api/v2_EN.md) · [Documentation](#documentation)

</div>

![File workspace with audio import, two-voice sample and transcription settings](docs/images/start-en.webp)

## Quick start

Already have a server? Open its `/web-ui`. Choose **Preview transcript** to try playback, edits and export without uploading audio. **Test with example** creates a shared task after confirmation.

### Use an AI agent

[Daily usage guide](skills/qwen3-asr-service/references/usage_EN.md) · [View SKILL.md](skills/qwen3-asr-service/SKILL.md) · [Open plain text](https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/skills/qwen3-asr-service/SKILL.md)

**Skill URL** · Paste this into a client that imports skills by URL.

```text
https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/skills/qwen3-asr-service/SKILL.md
```

**Send to your agent** · Copy this request and specify the target host or an existing service URL.

```text
Read and follow https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/skills/qwen3-asr-service/SKILL.md
Use my designated host. Ask if I haven't specified one. Reuse an existing service without redeploying it.
For a new install, check the hardware, choose a compatible build, enable the Web UI and streaming, and bind to loopback.
Test with the bundled review.wav. Report the URL, working features and start/stop commands. Preserve data and keep secrets private.
```

**Daily use** · Try “Use `$qwen3-asr-service` with my existing server. Resume the interview folder, label speakers and applause, and export subtitles and a task report.” You can also manage authorized voiceprints, choose a video audio track or search and export past tasks.

**Offline installation** · Under **Quick help → Agent Skill**, copy **Full text** for single-file use or download the ZIP for resumable batches and exports. The helper uses the Python 3.10+ standard library. Use FFprobe for containers such as M4A. Video and track selection need FFprobe and FFmpeg. Extracting clips needs FFmpeg. Extract into your skills directory or run the Codex example below from the repository root. It preserves an existing installation.

```bash
dest="${CODEX_HOME:-$HOME/.codex}/skills/qwen3-asr-service"
src="skills/qwen3-asr-service"
if [ ! -e "$dest" ]; then
  mkdir -p "$dest/scripts" "$dest/references" &&
  cp "$src/SKILL.md" "$dest/" &&
  cp "$src/scripts/asr.py" "$dest/scripts/" &&
  cp "$src/references/usage.md" "$src/references/usage_EN.md" "$dest/references/"
fi
```

For an existing server, try “Use `$qwen3-asr-service` with my `ASR_URL` to turn `meeting.wav` into TXT and SRT. Check speaker labels and word timings and keep the task ID. Use the existing service only.” Supply credentials through a trusted runtime environment.

### Install the bundled service

From the repository root, run `bash manage.sh` on Linux or macOS, or `.\manage.ps1` in Windows PowerShell. Choose Docker or a Python virtual environment. See [deployment](docs/deployment_EN.md) for requirements and manual setup. When upgrading a v1 environment, update dependencies first and preserve existing configuration and data.

Alternatively, build the CPU image directly from this checkout. This path requires Docker and runs without a GPU. The first start downloads the required weights. Separate named volumes hold models and task data.

```bash
docker build -f docker/Dockerfile.cpu -t qwen3-asr:local-cpu .
docker run -d --name qwen-asr -p 127.0.0.1:8765:8765 \
  -v qwen-models:/app/models -v qwen-data:/app/data \
  qwen3-asr:local-cpu --no-config --web --enable-stream --enable-task-store --model-size 0.6b
docker logs --tail 30 qwen-asr
```

For normalized Chinese text, append `--enable-itn` after `--model-size 0.6b` in the `docker run` command above. The example uses `--no-config`, so it skips `config.yaml`. This CPU image includes the ITN dependencies. OpenVINO does not support context or hotwords. See [backend support](docs/deployment_EN.md#experimental-offline-options).

Check readiness and available features from the host. When `status` is `ready`, open `http://127.0.0.1:8765/web-ui`.

```bash
curl -fsS http://127.0.0.1:8765/v2/health
curl -fsS http://127.0.0.1:8765/v2/capabilities
```

See [Docker deployment](docs/deployment_EN.md#docker-deployment) for published images, GPU, vLLM, CPU gateways and Compose. The `latest` tags follow image releases. Pin an image tag or build the corresponding source revision for a specific version. Use `--no-web` for API only, or [install the UI independently](docs/webui_EN.md#standalone-ui) alongside an existing ASR service.

### Make your first API call

From the repository root, submit the bundled English synthetic dialogue to the loopback service above. If authentication is enabled, add `-H "Authorization: Bearer $ASR_API_KEY"` to protected requests. A remote gateway forwards speech chunks to its configured upstream.

```bash
curl -fsS http://127.0.0.1:8765/v2/asr/sync \
  -F file=@asr-service/app/web/assets/example/review.wav -F language=en
```

Read `full_text` and `segments` directly. Check `warnings` and individual segments for missing timings or speaker labels. For long files, save the task ID and poll instead of resubmitting.

| Goal | Entry point | Result |
| --- | --- | --- |
| Transcribe a short clip now | [`POST /v2/asr/sync`](docs/api/v2/transcription_EN.md#synchronous-transcription) | Direct response without a task record. A busy offline slot returns 503 |
| Track background work | [`POST /v2/asr`](docs/api/v2/transcription_EN.md#submit-asr-task) | Poll [`GET /v2/tasks/{task_id}`](docs/api/v2/tasks_EN.md) with `task_id` and read `result` on completion |
| Transcribe live speech | [`WS /v2/asr/stream`](docs/api/v2/transcription_EN.md#real-time-transcription) | Whole utterances or incremental text, depending on backend |
| Load engines inside Python | [`open_offline()`](docs/development_EN.md#call-the-offline-pipeline-from-python) | Reuse one instance for `transcribe()` or queued `submit()` calls |

## Features

| Need | Choice |
| --- | --- |
| Local file transcription | `standard` runs OpenVINO on CPU or Transformers on CUDA. Process WAV, MP3, FLAC, M4A and other formats. Speech detection finds input chunks. Pauses, punctuation and speaker turns shape sentences |
| Technical terms (experimental) | Give standard Transformers or offline vLLM [a short description and a few hotwords](docs/api/v2/transcription_EN.md#experimental-offline-options) to help recognize names and specialist terms |
| Normalized Chinese text (experimental) | [Enable inverse text normalization (ITN)](docs/deployment_EN.md#optional-chinese-itn-experimental), select Chinese and opt in per file request. Read “百分之十二点五” as “12.5%” while keeping the original text and word timings |
| Text while speaking | [Local vLLM](docs/vllm-vs-standard_EN.md) or remote with a separate streaming backend. For live word timings or speaker labels, choose standard with the relevant models loaded |
| Separate model hosting | A [remote gateway](docs/architecture_EN.md#where-recognition-runs) segments audio locally, sends speech chunks upstream and can align words and label speakers locally |
| Speaker labels and names | `--enable-speaker` provides anonymous labels. Matching enrolled identities also requires the [voiceprint library](docs/api/v2/speakers_EN.md), authentication and an identification request. Authorized clients can request `speaker_id` |
| Sound classification | Optional PANNs or YAMNet events and scenes. Use [`POST /v2/audio/tag`](docs/api/v2/transcription_EN.md#audio-tagging) for tagging alone |
| Existing clients | Enable [OpenAI and DashScope compatibility](docs/api/compat_EN.md) independently for file and live transcription. Check the supported fields and protocols first |

The model and device are selected at startup. The UI adjusts options for an individual file or session. The [architecture guide](docs/architecture_EN.md) follows requests through the system and explains why some segments lack timestamps.

## Preview

**File review** combines the playback timeline, speaker filters and export. The bundled reference transcript lets you try editing without inference.

![A two-voice example with an A/B/A timeline, searchable transcript and speaker details](docs/images/offline-en.webp)

**Live transcription** shows a file simulation with the same synthetic conversation played twice. The server returned the visible text, scene scores and word counts. Inferred speaker labels can differ from the reference.

![Live workspace with stream progress, expanded scene scores and session settings](docs/images/online-en.webp)

[Mobile screenshots and controls](docs/webui_EN.md#on-a-phone) · [Sample source and licensing](asr-service/app/web/assets/example/README.md)

## Documentation

| Document | Contents |
|----------|----------|
| [Deployment Guide](docs/deployment_EN.md) | System requirements, Linux / Windows / Docker deployment, operation modes, Web UI, graceful shutdown |
| [Web UI guide](docs/webui_EN.md) | First transcription, editing, export, standalone setup, same-origin proxy, upgrade and rollback |
| [Configuration Reference](docs/configuration_EN.md) | Full startup-parameter table, config.yaml, environment variables, task persistence, built-in constants |
| [Tuning & Troubleshooting](docs/troubleshooting_EN.md) | Realtime vs offline differences, noise-gate & VAD threshold trade-offs, recommended config by content type, triage cheat sheet |
| [vLLM vs Standard](docs/vllm-vs-standard_EN.md) | Feature differences of the vLLM engine vs the default standard mode (selection & upgrade guide) |
| [API Reference v2 (default)](docs/api/v2_EN.md) | Offline batch processing, health / capabilities, real-time WebSocket protocol |
| [API Reference v1 (legacy)](docs/api/v1_EN.md) | Legacy-client compatibility notes and versioning conventions |
| [Compatibility APIs](docs/api/compat_EN.md) | OpenAI and DashScope file and realtime protocol mappings and limits |
| [Architecture](docs/architecture_EN.md) | Request paths, the CPU gateway, live events and a source map |
| [Development Guide](docs/development_EN.md) | Dev environment, testing, E2E smoke, single-schema / docs / compat-layer conventions |
| [Contributing](CONTRIBUTING.md#english) | AI-assisted development, test datasets, daily Quick checks and pre-release Benchmark runs |
| [Agent Skill](skills/qwen3-asr-service/SKILL.md) | Setup, batches, voiceprints, sound events, video subtitles and history |
| [Third-Party Notices](THIRD_PARTY_NOTICES.md) | Licenses and attributions for bundled models and dependencies |

---

If you find this project helpful, please consider giving a star on [GitHub](https://github.com/LanceLRQ/qwen3-asr-service) and [Docker Hub](https://hub.docker.com/r/lancelrq/qwen3-asr-service) — it really helps!

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=LanceLRQ/qwen3-asr-service&type=Date)](https://www.star-history.com/#LanceLRQ/qwen3-asr-service&Date)
