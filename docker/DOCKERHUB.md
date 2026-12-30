# Qwen3-ASR Service

[English](#features) · [中文](#特性) · [GitHub](https://github.com/LanceLRQ/qwen3-asr-service) · [Tags](https://hub.docker.com/r/lancelrq/qwen3-asr-service/tags)

## Features

Transcribe files, follow live speech and review timed segments in a browser. Use the native v2 API or enable the OpenAI and DashScope adapters. The same API can run recognition locally or delegate speech chunks to a separate model server.

![File transcription and speaker timeline](https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/docs/images/offline-en.webp)

### Pick an image

| Published tag family | Linux platform | Runtime | Choose it for |
| --- | --- | --- | --- |
| [`latest`, `X.Y.Z`](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docker/Dockerfile) | amd64 | NVIDIA CUDA, Transformers | Local GPU, optional alignment and whole-utterance streaming |
| [`latest-cpu`, `X.Y.Z-cpu`](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docker/Dockerfile.cpu) | amd64, arm64 | Python 3.12, CPU PyTorch, OpenVINO | Local CPU transcription or a CPU gateway to an independent model service |
| [`latest-vllm`, `X.Y.Z-vllm`](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docker/Dockerfile.vllm) | amd64 | NVIDIA CUDA, vLLM | Incremental live text and offline transcription |

Replace `X.Y.Z` with an available release. Pin a version or digest for repeatable upgrades. Both CPU architectures use `-cpu`. GPU images require a compatible NVIDIA driver and container GPU support.

**This page tracks the source tree.** Publishing the description and releasing the images are separate steps. Older releases such as 2.4.2 predate the native sync endpoint, remote gateway and redesigned UI. To use unreleased features, [build the matching checkout](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/deployment_EN.md#docker-deployment). The standalone web host and CPU API-only target are source builds.

### Quick start

Pick one command in [Run a container](#run-a-container). These examples publish only on the host loopback interface. The first launch may take time to download weights. Check the logs, wait for `ready`, then open `http://127.0.0.1:8765/web-ui`. Preview uses a bundled reference. Testing with the sample uploads it to the service.

### Runtime and storage

| Path or option | Behavior |
| --- | --- |
| `/app/models` | Persistent weights. A local CPU model uses OpenVINO. A remote gateway needs FSMN and any optional auxiliary weights |
| `/app/data` | Task history (`tasks.db`) and optional voiceprints (`speakers.db`). Back up before upgrades. Use separate writable data volumes for independent servers |
| `/app/logs` | Mount for persistent logs. Use `docker logs` for container output |
| `/app/config.yaml` | Mount an existing file here and omit `--no-config`. CLI overrides YAML, then environment, then defaults. An empty `api_key` in YAML overrides the environment |
| `--web`, `--no-web` | Serve or disable the UI. `--no-web` keeps the API and FastAPI `/docs` available |
| `--enable-stream`, `--enable-task-store` | Enable native streaming and persistent task history. vLLM always streams |
| `--enable-speaker`, `--enable-speaker-db` | Anonymous labels, then optional identity matching. The library also requires authentication |
| `--enable-openai-api`, `--enable-dashscope-api` | Enable inbound adapters. Remote inference is a separate deployment choice |

For shared deployments, configure authentication and a trusted HTTPS proxy with WebSocket upgrade support. Pass a preconfigured key with `-e ASR_API_KEY` before the image name. Send `Authorization: Bearer …` on protected requests. Health and capabilities are public. Check actual authentication with `GET /v2/policy` on supported releases.

## Run a container

Choose one command for a fresh install. 首次安装任选一条命令，示例使用相同的名称和端口。

**CPU · amd64 / arm64**

```bash
docker run -d --name qwen-asr -p 127.0.0.1:8765:8765 \
  -v qwen-models:/app/models -v qwen-data:/app/data \
  lancelrq/qwen3-asr-service:latest-cpu \
  --no-config --web --enable-stream --enable-task-store --model-size 0.6b
```

**NVIDIA GPU · standard**

```bash
docker run -d --gpus all --name qwen-asr -p 127.0.0.1:8765:8765 \
  -v qwen-models:/app/models -v qwen-data:/app/data \
  lancelrq/qwen3-asr-service:latest \
  --no-config --web --enable-stream --enable-task-store --model-size 0.6b --enable-align
```

**NVIDIA GPU · vLLM**

```bash
docker run -d --gpus all --name qwen-asr -p 127.0.0.1:8765:8765 \
  -v qwen-models:/app/models -v qwen-data:/app/data \
  lancelrq/qwen3-asr-service:latest-vllm \
  --no-config --web --enable-task-store --model-size 0.6b
```

**Readiness · 检查就绪与能力**

```bash
docker logs --tail 30 qwen-asr
curl -fsS http://127.0.0.1:8765/v2/health
curl -fsS http://127.0.0.1:8765/v2/capabilities
```

**File API · 文件转写**

Use an authorized local `audio.wav`. For long recordings submit once and replace `TASK_ID` with the returned `task_id`. 使用获准的本地录音。长录音只提交一次，将返回的任务编号填入 `TASK_ID`。

```bash
curl -fsS http://127.0.0.1:8765/v2/asr -F file=@audio.wav
curl -fsS http://127.0.0.1:8765/v2/tasks/TASK_ID
```

For a separate short clip on versions with native sync, use the direct result instead of polling. 支持原生同步的版本还可对短录音直接取结果，不创建任务。

```bash
curl -fsS http://127.0.0.1:8765/v2/asr/sync -F file=@short.wav
```

### Docker Compose

From the source root, prepare a regular `asr-service/config.yaml` file first. Inspect its settings before starting. The CPU example binds to loopback. The supplied GPU and vLLM Compose files publish host ports 8765 and 8766 on all interfaces by default. Review the bind address and authentication before using them.

从源码仓库根目录执行。先准备好普通文件 `asr-service/config.yaml` 并核对设置。下方 CPU 示例仅发布到回环地址。仓库的 GPU、vLLM 编排默认分别向所有网卡发布 8765、8766，请先检查绑定地址与鉴权。

```bash
[ -e asr-service/config.yaml ] || cp -n asr-service/config.example.yaml asr-service/config.yaml
export ASR_CPU_BIND=127.0.0.1:8765
docker compose -f docker/docker-compose.cpu.yml config --quiet
docker compose -f docker/docker-compose.cpu.yml up -d
```

[Compose files](https://github.com/LanceLRQ/qwen3-asr-service/tree/main/docker) · [Deployment and rollback](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/deployment_EN.md) · [Configuration](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/configuration_EN.md) · [Architecture](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/architecture_EN.md) · [Web UI](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/webui_EN.md) · [API v2](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/api/v2_EN.md) · [Agent Skill](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/skills/qwen3-asr-service/SKILL.md)

## 特性

文件转写、实时推流和说话人校对共用 v2 服务。既可以在本机执行识别，也可以用 CPU 网关调用独立的模型服务。可按需开启 OpenAI 与 DashScope 兼容接口。

![使用随包合成对话模拟推流，查看实时定稿、说话人和场景得分](https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/docs/images/online.webp)

### 选择镜像

| 发布标签 | Linux 平台 | 运行环境 | 适用场景 |
| --- | --- | --- | --- |
| `latest`、`X.Y.Z` | amd64 | NVIDIA CUDA、Transformers | 本地 GPU、可选词级对齐、整句实时 |
| `latest-cpu`、`X.Y.Z-cpu` | amd64、arm64 | Python 3.12、CPU PyTorch、OpenVINO | 本机 CPU 识别或 CPU 网关 |
| `latest-vllm`、`X.Y.Z-vllm` | amd64 | NVIDIA CUDA、vLLM | 边说边出字，同时支持文件转写 |

`X.Y.Z` 需替换为已有的版本号。生产部署建议固定版本或镜像摘要。两种 CPU 架构共用 `-cpu` 标签。显卡版需要匹配的 NVIDIA 驱动和容器 GPU 支持。

**介绍页与镜像分别发布。** 2.4.2 等旧镜像没有新版原生同步、remote 网关和新版网页。体验尚未发布的功能，请[用对应源码构建](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/deployment.md#docker-部署)。独立网页和 CPU 纯 API 镜像需要从源码构建。

### 快速启动

按上面的[容器命令](#run-a-container)选择一个版本。首次启动需下载模型。查看日志，等待健康检查返回 `ready`，然后打开 `http://127.0.0.1:8765/web-ui`。查看示例稿读取固定内容，用示例测试服务会上传录音。

### 配置与存储

| 路径或参数 | 作用 |
| --- | --- |
| `/app/models` | 保存模型权重。本地 CPU 使用 OpenVINO，remote 网关仍需 FSMN 和启用的辅助模型 |
| `/app/data` | 任务历史 `tasks.db` 和可选声纹库 `speakers.db`。升级前备份，不同服务实例分开挂载可写数据卷 |
| `/app/logs` | 挂载后保留文件日志，容器输出可用 `docker logs` 查看 |
| `/app/config.yaml` | 挂载已存在的配置文件，去掉 `--no-config`。优先级从高到低为命令行、YAML、环境变量、默认值。空 `api_key` 也会覆盖环境变量 |
| `--web`、`--no-web` | 启用或关闭网页，关闭后仍可调用 API 和 FastAPI `/docs` |
| `--enable-stream`、`--enable-task-store` | 启用实时接口与任务持久化。vLLM 始终开启实时转写 |
| `--enable-speaker`、`--enable-speaker-db` | 分别启用匿名分人和声纹库，后者还需开启鉴权 |
| `--enable-openai-api`、`--enable-dashscope-api` | 开启入站兼容接口，是否调用远端模型另行配置 |

共享部署时配置鉴权和支持 WebSocket 升级的 HTTPS 代理。在镜像名前加 `-e ASR_API_KEY` 传入已设置的环境变量，受保护的请求携带 Bearer 认证头。健康与能力查询免认证，支持策略查询的版本可用 `GET /v2/policy` 验证密钥。

### CPU 网关与独立网页 / Gateway and standalone UI

- **Remote** — Use the CPU image with `--serve-mode remote`. Set `ASR_REMOTE_BASE_URL` (including `/v1`), `ASR_REMOTE_API_KEY` and the matching `--remote-model`. Confirm audio may go upstream. Incremental streaming needs an additional `--remote-stream-url`. Check `stream.partial_results` separately from offline capabilities.
- **CPU 网关**使用 CPU 镜像，配置 `--serve-mode remote`、含 `/v1` 的 `ASR_REMOTE_BASE_URL`、上游密钥 `ASR_REMOTE_API_KEY` 和正确的 `--remote-model`。确认音频允许转发。句中增量另需 `--remote-stream-url`，实际能力以 `stream.partial_results` 为准。
- **Web only** — Build `docker/Dockerfile.web`. Route `/web-ui` to the web host and `/v2/` to ASR through one origin. For a CPU API image without the UI, build `docker/Dockerfile.cpu` with `--target api`.
- **独立网页**用 `docker/Dockerfile.web` 构建，同源代理将 `/web-ui` 指向网页宿主，`/v2/` 指向识别服务。构建不包含网页文件的 CPU 镜像用 `docker/Dockerfile.cpu` 和 `--target api`。

[部署与回退](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/deployment.md) · [配置手册](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/configuration.md) · [架构图解](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/architecture.md) · [网页使用](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/webui.md) · [API v2](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/api/v2.md) · [兼容协议](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/docs/api/compat.md) · [复制 Agent Skill](https://github.com/LanceLRQ/qwen3-asr-service/blob/main/skills/qwen3-asr-service/SKILL.md)
