# Qwen3-ASR Service 部署指南

**中文** | [English](deployment_EN.md)

第一次使用可按[一体服务快速开始](../README_zh.md#安装一体服务)运行 CPU 容器，也可以把 [Agent Skill](../skills/qwen3-asr-service/SKILL.md) 交给自己的 Agent。已有服务可以[只部署网页](webui.md#独立网页)或直接调用 [HTTP API](api/v2.md)。

## 三种运行模式

| `--serve-mode` | 识别在哪里执行 | 实时文字 | 文件词时间 |
| --- | --- | --- | --- |
| `standard` | 本机 CUDA 或 CPU OpenVINO | `--enable-stream` 开启整句返回 | CUDA 加载对齐器后可用，本地 CPU 提供句级时间 |
| `vllm` | 本机 CUDA，独立镜像 | 默认开启句中增量 | 可选 vLLM 对齐器 |
| `remote` | 本地切片，HTTP 上游识别 | `--enable-stream` 开启整句返回，句中增量另接流式上游 | 上游提供或网关对齐 |

先选运行模式，再决定网页如何部署。三种模式都可随服务提供网页，也都可以 `--no-web` 启动。见[架构图解](architecture.md)和[分模式能力矩阵](api/v2/basics.md#按模式选择能力)。模型配置在启动时生效，单次请求只能使用已装配的能力。

## 目录

- [系统要求](#系统要求)
  - [离线转写增强（实验性）](#离线转写增强实验性)
  - [选装中文 ITN（实验性）](#选装中文-itn实验性)
- [Linux 部署](#linux-部署)
- [Windows 部署（Python Embeddable）](#windows-部署python-embeddable)
- [启用 API 认证](#启用-api-认证)
- [Docker 部署](#docker-部署)
- [交互式管理脚本](#交互式管理脚本)
- [验证服务](#验证服务)
- [三种运行模式](#三种运行模式)
- [CPU 模式说明](#cpu-模式说明)
- [Web UI](#web-ui)
- [安全终止](#安全终止)

---

## 系统要求

ASR 容器已包含 Python、FFmpeg 和对应运行依赖。独立网页宿主无需推理依赖或 FFmpeg。使用源码安装时，Linux 的 `setup.sh` 检查 Python 3.12，macOS 脚本检查 3.10 或 Homebrew 3.12。识别主机需安装 FFmpeg。CUDA 部署需匹配的 NVIDIA GPU 和驱动，GPU 容器还需容器运行时支持。

```bash
# 安装 ffmpeg (Ubuntu/Debian)
apt install ffmpeg

# 确认 GPU 环境（可选）
nvidia-smi
```

### 离线转写增强（实验性）

场景提示和热词在识别时生效，无需安装 ITN。中文逆文本规范化（ITN）在识别后生成阅读稿，默认关闭。三项可单独使用。下表对应当前源码构建的镜像，实际可用项以 [`GET /v2/capabilities`](api/v2/basics.md#按模式选择能力) 为准。

| 运行方式 | 场景提示 `context` | 热词 `hotwords` | 中文 ITN | 镜像预装 ITN 依赖 |
| --- | --- | --- | --- | --- |
| standard GPU（Qwen Transformers） | 支持 | 支持 | 可启用 | 是 |
| standard CPU（OpenVINO） | 不支持 | 不支持 | 可启用 | 是 |
| vLLM 离线 | 支持 | 支持 | 可启用 | 否 |
| remote 离线 | 不支持 | 不支持 | 网关本地可启用 | 取决于网关镜像 |
| 实时转写 | 不支持 | 不支持 | 不支持 | — |

### 选装中文 ITN（实验性）

只做常规转写或使用场景和热词时，无需安装 ITN 依赖。服务默认不加载 wetext。使用已预装依赖的镜像时，直接从第 2 步开始。

1. **安装依赖。** 在 `asr-service/` 下，源码新装用 `bash setup.sh --with-itn`，vLLM 独立环境用 `bash setup.sh --vllm --with-itn`，Windows 用 `.\setup.ps1 -WithITN`。已有环境用服务的解释器执行 `python -m pip install -r requirements-itn.txt`，再运行 `python -m pip check`。便携版沿用脚本选定的安装目录。
2. **启用服务。** 在加载的 `config.yaml` 中设置 `enable_itn: true` 并重启，或启动时加 `--enable-itn`。在 `GET /v2/capabilities` 中确认 `features.itn.auxiliary` 为 `wetext`。缺少依赖或自检失败时，基础转写仍可用。
3. **请求阅读稿。** 在 WebUI 中选择中文并勾选 ITN，或在[离线请求](api/v2/transcription.md#中文-itn-的改写范围)中同时发送 `language=zh` 和 `with_itn=true`。仅安装或启用服务不会改变原有请求的输出。

内网部署需按目标系统、架构和 Python 版本备齐 wheel，规则随 wetext 安装。使用 vLLM 镜像时，可在派生镜像中用服务的 Python 安装 `/app/requirements-itn.txt` 中的依赖。独立 WebUI 无需安装，ITN 运行在 ASR 服务端。

### GPU 模式 PyTorch 版本要求

standard 模式以 [requirements-api.txt](../asr-service/requirements-api.txt) 为准，当前锁定 torch 和 torchaudio 2.6.0、torchvision 0.21.0。安装后在目标环境执行 `python -m pip check` 核对依赖。vLLM 请使用独立环境和它自己的依赖清单。

## Linux 部署

### 1. 初始化环境

```bash
cd asr-service
bash setup.sh
```

### 2. 启动服务

```bash
# 默认模式（首次启动按模板生成 config.yaml，模板指定 0.6b）
bash start.sh

# GPU 全功能模式（1.7B 模型 + 对齐）
bash start.sh --model-size 1.7b --enable-align

# GPU 轻量模式（0.6B 模型，关闭对齐）
bash start.sh --model-size 0.6b --no-align

# CPU 模式（OpenVINO INT8 推理，无需显卡）
bash start.sh --device cpu --model-size 0.6b

# CPU 模式 + 1.7B 模型（更高精度，需更多内存）
bash start.sh --device cpu --model-size 1.7b

# 自定义 VAD 切片合并时长（默认 5 秒）
bash start.sh --max-segment 15

# 指定模型下载源（国内推荐 modelscope，海外用 huggingface）
bash start.sh --model-source modelscope
bash start.sh --model-source huggingface
```

服务默认监听 `http://127.0.0.1:8765`（仅本机访问）。如需局域网访问：

```bash
bash start.sh --host 0.0.0.0
bash start.sh --host 0.0.0.0 --port 9000
```

> 启动参数也可以写进 `config.yaml` 统一管理（首次启动已自动生成），全部参数与优先级规则见 [配置文档](configuration.md)。

## Windows 部署（Python Embeddable）

Windows 可使用 Python Embeddable Package 实现独立便携部署：

1. 下载 [Python 3.12 Embeddable Package](https://www.python.org/downloads/windows/) 放入 `bin/` 目录
2. 下载 [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) 并将 `ffmpeg.exe` 放入 `bin/` 目录
3. 运行初始化脚本（PowerShell）：
   ```powershell
   cd asr-service
   .\setup.ps1
   ```
4. 启动服务：
   ```powershell
   .\start.ps1 --device cuda --model-size 0.6b --host 0.0.0.0
   ```

> 💡 推荐使用 PowerShell 脚本（`.ps1`）。同名的 `.bat`（`setup.bat` / `start.bat`）仅作旧版 cmd 兼容保留，新环境下不保证可正常运行；如遇问题请改用 `.ps1`。首次运行若提示执行策略限制，可用 `powershell -ExecutionPolicy Bypass -File .\setup.ps1`。

## 启用 API 认证

启用密钥后，提交任务、查询历史和策略等受保护的请求需携带 Bearer Token。`GET /v2/health` 和 `GET /v2/capabilities` 免认证，声纹库必须配置密钥。实时鉴权见[协议说明](api/v2/transcription.md#鉴权)。

用运行环境提供 `ASR_API_KEY`。优先级由高到低为命令行、YAML、支持的环境变量、内置默认值。新模板默认从环境读取密钥。旧配置中的 `api_key: ""` 会关闭鉴权，使用环境变量时请注释或删除该行。Docker 在镜像名前加 `-e ASR_API_KEY`，GPU 和 vLLM 的 Compose 示例还需显式启用环境变量转发。

配置后先匿名访问 `/v2/policy`，预期 401，再带认证头访问，预期 200。匿名也返回 200 表示接口允许匿名访问。旧服务请先检查 `task_history.policy`。

```bash
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/v2/policy
curl -fsS -H "Authorization: Bearer $ASR_API_KEY" http://127.0.0.1:8765/v2/policy
```

## Docker 部署

以下命令从仓库根目录执行。从 [Docker Hub](https://hub.docker.com/r/lancelrq/qwen3-asr-service/tags) 选择包含所需接口的版本，固定标签或镜像摘要。需要自行构建时，按下表选择镜像。

| 目标 | 发布标签 | 当前源码构建命令 |
| --- | --- | --- |
| standard 显卡版，NVIDIA amd64 | `latest` 或 `X.Y.Z` | `docker build -f docker/Dockerfile -t qwen-asr:gpu .` |
| 本地 CPU 或 remote 网关，amd64 和 arm64 | `latest-cpu` 或 `X.Y.Z-cpu` | `docker build -f docker/Dockerfile.cpu -t qwen-asr:cpu .` |
| 本地 vLLM，NVIDIA amd64 | `latest-vllm` 或 `X.Y.Z-vllm` | `docker build -f docker/Dockerfile.vllm -t qwen-asr:vllm .` |
| CPU 纯 API，不含网页文件 | 本地构建 | `docker build -f docker/Dockerfile.cpu --target api -t qwen-asr:api .` |
| 独立网页宿主 | 本地构建 | `docker build -f docker/Dockerfile.web -t qwen-asr:web .` |

### 使用预构建镜像

```bash
docker run -d --gpus all --name qwen-asr -p 127.0.0.1:8765:8765 \
  -v qwen-models:/app/models -v qwen-data:/app/data \
  lancelrq/qwen3-asr-service:latest \
  --no-config --model-size 0.6b --web --enable-stream --enable-task-store
```

上例使用 `--no-config`，会跳过 `config.yaml`。要启用中文 ITN，请选用包含该功能和依赖的镜像，在 `--enable-task-store` 后追加 `--enable-itn`。已有容器需保留原卷并用新参数重建。使用下方 Compose 配置时，可直接在挂载的 `asr-service/config.yaml` 中设置 `enable_itn: true` 后重启服务。

使用本地构建时把镜像名换成 `qwen-asr:gpu`。CPU 主机去掉 `--gpus all`，使用 `qwen-asr:cpu` 或 `lancelrq/qwen3-asr-service:latest-cpu`，两种 CPU 架构共用同一标签。`/app/models` 保存权重，`/app/data` 保存任务库和声纹库，文件日志可挂载 `/app/logs`。重建容器保留卷，升级前仍需备份。见[独立网页与纯 API 的运行命令](webui.md#部署方式)。

### 使用 docker-compose

三个编排文件都会挂载 `asr-service/config.yaml`。首次启动前确保它是**普通文件**。如果此前被挂载成了目录，先核对内容再处理。检查配置后任选一种部署。下例保留已有配置并将 CPU 服务端口绑定到回环地址。

```bash
[ -e asr-service/config.yaml ] || cp -n asr-service/config.example.yaml asr-service/config.yaml
export ASR_CPU_BIND=127.0.0.1:8765
docker compose -f docker/docker-compose.cpu.yml config --quiet
docker compose -f docker/docker-compose.cpu.yml up -d
```

使用自建 CPU 镜像时，在 `up` 前执行 `export ASR_CPU_IMAGE=qwen-asr:cpu`。GPU 编排 `docker/docker-compose.yml` 和 `docker/docker-compose.vllm.yml` 默认分别向所有网卡发布 8765、8766。启动前限制暴露范围并配置鉴权。并行运行多个实例时要隔离可写数据目录和端口。停止上述 CPU 服务用 `docker compose -f docker/docker-compose.cpu.yml down`。

### CPU 网关接独立文件转写服务

![网关切片和处理结果，上游识别语音](images/gateway.svg)

从干净的仓库根目录构建。先启动提供 `GET /v1/models` 和 `POST /v1/audio/transcriptions` 的服务，确认别名为 `qwen3-asr`。示例假设上游监听宿主机上容器可达的地址，已导出网关密钥 `ASR_API_KEY` 与上游密钥 `ASR_REMOTE_API_KEY`，且已备好 FSMN。分机部署请换成可达的上游基址，含 `/v1`。同一 Compose 网络也可用服务名。容器内 `127.0.0.1` 只指向网关。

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

示例中的 `run` 是临时目录。长期运行请使用持久目录保存配置、模型、日志和数据。服务就绪后核对 `device=cpu`、`asr_backend=remote`、`stream.backend=vad-offline`，用[三种调用示例](api/v2/transcription.md)处理有声录音。要使用自己构建的镜像，请保留 `ASR_CPU_IMAGE`，省略时 Compose 默认使用 `latest-cpu`。

| 功能 | CPU 镜像中的依赖 | 放入网关 models 目录的权重 |
|---|---|---|
| 文件转写、整句实时 | httpx、FunASR、CPU torch 和 torchaudio、FFmpeg | `vad/fsmn`，来自 `iic/speech_fsmn_vad_zh-cn-16k-common-pytorch` |
| 离线补词时间 | qwen-asr 0.0.6 提供 Qwen3ForcedAligner | `align/0.6b`，来自 `Qwen/Qwen3-ForcedAligner-0.6B`，设置 `remote_enable_align: true` |
| 离线说话人分离 | CAM++、SciPy、scikit-learn | `speaker/campplus`，来自 `iic/speech_campplus_sv_zh-cn_16k-common`，设置 `enable_speaker: true` |

软件包已随镜像安装。只挂所需辅助权重，无需本地 ASR 或 GPU。示例的 `MODEL_SOURCE=manual` 禁止缺权重时自动下载，配置中需省略 `model_source`。改变开关后重建容器，核对 `features`、实际 `segments` 和 `warnings`。缺对齐器时可继续转写，请求词时间会收到 `with_words` 提示。上游拒绝鉴权或不可达时，先检查基址、模型别名、监听地址和两组密钥。模型发现失败会阻止启动，运行中失败则同步返回 502、任务状态为 `failed`。

#### 从 v2.4.2 升级与回退

1. 记下旧镜像 ID、原配置、挂载及环境变量来源。停止旧容器，完整备份配置和整个数据目录，包含 SQLite 旁文件、声纹模板及自定义路径。保留原模型目录和旧版编排。
2. 用数据副本和新镜像先验证原 OpenVINO 配置，再用独立副本切至上述 remote 配置。保留原鉴权、任务持久化开关和保留期。使用声纹库时还需原 CAM++ 权重、`enable_speaker`、`enable_speaker_db` 与原登记策略。未获授权请关闭自动登记。
3. 用原客户端提交 `POST /v1/asr`，核对 `GET /v1/asr/{task_id}`、`/v2/tasks?history=true` 和 `/v2/speakers`。重启后再次查询新旧任务并用获授权样本验证匹配。回退时停掉网关，单独保存升级后的新数据，用原镜像、原配置和升级前数据快照重新启动。升级后新增记录不在旧快照中，旧版本只读原格式配置。

### 远端整句实时

远端整句实时可复用同一配置，在服务启动命令后加 `--enable-stream`，按客户端需要添加 `--enable-openai-api` 或 `--enable-dashscope-api`。本地 VAD 切出语音段后，上游逐段转写。客户端在结束时发送协议规定的结束信号以接收尾句。

远端整句模式只在文件转写时提供词级对齐和说话人标注。实时会话可用的功能见 `GET /v2/capabilities` 中的 `stream`。接入方式见[原生实时转写](api/v2/transcription.md#实时转写)和[兼容接口](api/compat.md)。

### 远端增量实时转写

在上游 Qwen ASR 环境运行 `qwen-asr-demo-streaming --host 127.0.0.1 --port 8000`。网关保留离线 API 基址和模型配置，加上 `--enable-stream --remote-stream-url http://127.0.0.1:8000`。分机部署时填写网关可访问的 demo 地址，只填 origin，省略 API 路径。原生和兼容端点共享一个实时会话名额，每个 demo 实例应专供一个网关进程使用。

客户端通过 `/compat/dashscope/api-ws/v1/realtime` 接入 Qwen 实时协议。网关通过 `/api/start`、`/api/chunk` 和 `/api/finish` 调用独立的 HTTP demo。该上游仅自动识别语种，请在可信网络部署。详见 [DashScope 接入指南](api/compat/dashscope.md)。

| remote 网关配置 | `stream.backend` | 返回行为 |
|---|---|---|
| 关闭实时，demo 地址可填可不填 | `null` | 离线请求使用 `remote_base_url`。 |
| 开启实时，省略 demo 地址 | `vad-offline` | 每个 VAD 段返回一个 final。 |
| 开启实时，提供 demo 地址 | `remote-qwen-streaming` | 句中返回 `partial`，句末返回 `final`。`partial_results=true`、`max_sessions=1`，实时无词时间和说话人标签。 |

按需启用兼容协议，查看 `GET /v2/capabilities` 的 `compat.realtime_protocols`、`compat.realtime_partial` 和 `stream.language_hint`。已有会话时，第二个连接会被拒绝。先结束当前会话，再发起新连接。文件转写仍使用独立的离线上游。

独立 demo 刚启动时，首条增量可能晚于句末。接入实时流量前，请先用一段有声录音预热，收到 `session.closed` 后再开始正式会话。

### vLLM 原生流式镜像（独立）

需要句中增量时选用独立的 vLLM 镜像，需 NVIDIA CUDA。实时转写恒开，离线仍用 `/v2/asr`。分段、标点和说话人能力见 [vLLM 配置](configuration.md#vllm-原生流式模式)。

```bash
# 核对配置和数据卷后，启动在宿主机端口 8766
docker compose -f docker/docker-compose.vllm.yml up -d

# 停止
docker compose -f docker/docker-compose.vllm.yml down

# 本地构建 vLLM 镜像（build.sh 选项 4）
bash docker/build.sh   # 选择 "4) vLLM"
```

服务固定单个 worker，vLLM 的 EngineCore 在独立子进程运行。源码安装时进入 `asr-service/`，使用独立环境 `venv-vllm/bin/python -m app.main --serve-mode vllm`。

| 资源 | 配置和检查 |
| --- | --- |
| 识别 | 挂载 `models/asr/0.6b` 或 `models/asr/1.7b`，由 Silero VAD 确认人声 |
| 离线词时间 | `--vllm-enable-align` 默认开启，对齐模型放在 `models/align/0.6b`。以 `word_timestamps` 和实际分段为准 |
| 离线说话人 | `--enable-speaker` 使用 `models/speaker/campplus` 下的 CAM++。要匹配身份还需鉴权和 `--enable-speaker-db` |
| 兼容协议 | `--enable-openai-api` 或 `--enable-dashscope-api` 同时开启对应的实时路由，见[事件说明](api/compat.md) |

**长录音对齐显存不足。** 对齐器运行在主进程，显存另计。`--gpu-memory-utilization` 只约束 EngineCore。`--vllm-infer-batch-size` 默认每批 4 块，设为 `-1` 才会一次处理全部块。先尝试降到 `1`，也可用 `--vllm-align-device cpu` 把对齐移至 CPU，或降低 EngineCore 的显存预算。不需要词时间时用 `--no-vllm-align`。

#### vLLM 启动日志说明（常见现象，非故障）

vLLM 模式启动/退出时，日志里会出现两条看似报错、实则**无害**的信息，可放心忽略：

1. **`ERROR … repo_utils.py … Error retrieving safetensors: Repo id must be in the form …`（会重试 2 次）**
   vLLM 推断模型精度时，对**本地模型目录**有一处上游怪癖：未先判本地路径，就把绝对路径当成 HF 仓库名去查 safetensors 元数据，被仓库名格式校验拒绝。该异常被 vLLM 内部捕获后即回落到从模型配置读取精度，**模型仍按 bfloat16 正常加载**，对功能与显存均无影响。`HF_HUB_OFFLINE=1` 也压不掉这条日志（格式校验发生在离线判断之前），无需理会。

2. **退出（`Ctrl+C` / `docker stop`）时 `Engine core proc EngineCore_DP0 died unexpectedly`**
   vLLM 把 CUDA 上下文放在独立 `EngineCore` 子进程，关闭时子进程随主进程退出，client 监控线程据此打印此行——是**正常的关闭现象**，不是崩溃。

**判断服务是否真正就绪**，以下面两个信号为准（而非有无上述 ERROR）：

```
INFO: Application startup complete.
INFO: Uvicorn running on http://<host>:<port>
```

```bash
curl -fsS http://127.0.0.1:8766/v2/health   # 上述 vLLM Compose 的宿主端口
# curl -fsS http://127.0.0.1:8765/v2/health   # 直接启动、使用默认端口时改用此命令
```

同时确认 `status` 为 `ready`、`mode` 为 `vllm`。若 standard 也在运行，检查 8765 可能得到另一个服务的就绪响应。

> 模型加载（torch.compile + 权重）约需数十秒，请等到上述 `Uvicorn running` 再判断，勿在加载途中误判失败。本地（非容器）`Ctrl+C` 退出后，若 `nvidia-smi` 显存未回落，说明 `EngineCore` 子进程残留，执行 `pkill -KILL -f EngineCore` 清理即可（容器部署由 PID 1 自动收割，无需手动处理）。

### 本地构建镜像

```bash
bash docker/build.sh
```

## 交互式管理脚本

项目在仓库根目录提供交互式管理脚本，统一管理 Docker 和本地 venv 两种运行方式：

```bash
# Linux / macOS
bash manage.sh

# Windows
.\manage.ps1
```

管理脚本支持：

- **Docker Compose 启动（config.yaml 驱动，推荐）**：首次使用自动从 `config.example.yaml` 生成 `config.yaml`，可直接编辑配置后启动/停止/重启容器、查看日志、切换 GPU/CPU/**vLLM** 编排
- Docker 管理（拉取镜像支持 GPU/CPU/**vLLM** 变体、构建镜像、参数向导启动/停止容器、查看日志）
- 虚拟环境管理（standard `venv` 与 **vLLM `venv-vllm`** 双环境的安装/卸载/查看信息）
- 启动服务（交互式配置参数，含 **`serve-mode` 选择 standard/vllm**，vLLM 自动用 venv-vllm 环境/`-vllm` 镜像，支持保存配置）

## 验证服务

在仓库根目录检查服务能力，仅向获准的识别服务发送随包合成对话。vLLM 编排请改用对应宿主机端口。启用鉴权时通过环境变量提供 `ASR_API_KEY`。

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

| 核对项 | 通过条件 |
| --- | --- |
| 就绪 | `status=ready`，核对 `mode`、`device` 和 `asr_backend`。CPU 网关的识别后端应为 `remote` |
| 功能 | 分别核对离线与 `stream` 字段，使用兼容接口时再核对 `compat` |
| 实际录音 | 示例应返回非空 `full_text` 和带时间的 `segments`，使用词时间和说话人前先检查 `warnings` |
| 网页与历史 | 开启网页时 `/web-ui` 可访问。确认允许创建测试任务后，用 `/web-ui/tasks` 重新打开该任务。实时另测最后一句是否完整 |

字段见[健康与能力查询](api/v2/basics.md)。省略 `model_size` 时 standard 在显存达到 6 GB 时选 1.7b，其他情况选 0.6b。本地 CPU 或显存低于 4 GB 时关闭本地 standard 对齐。

## CPU 模式说明

本节只适用于本地 standard 模式。CPU 网关的远端转写和可选对齐见上方部署说明。

- **模型精度**。使用下表的 INT8 权重。ARM64 运行时还会为 OpenVINO 指定 FP32 推理精度
- **纯 NumPy 预处理**：Mel 特征提取和 BPE 解码完全由 NumPy 实现，不依赖 torch/transformers 做推理
- **首次编译耗时**：OpenVINO 模型编译约 10-30 秒，仅在启动时执行一次
- **模型自动下载**：首次启动自动从 HuggingFace 下载 OpenVINO 格式模型

CPU 模式使用的 OpenVINO 模型：

| 模型大小 | HuggingFace 仓库 | 量化方式 |
|---------|-----------------|---------|
| 0.6B | `dseditor/Qwen3-ASR-0.6B-INT8_ASYM-OpenVINO` | INT8 非对称 |
| 1.7B | `dseditor/Qwen3-ASR-1.7B-INT8_OpenVINO` | INT8 |

## Web UI

| 部署方式 | 启动与访问 |
| --- | --- |
| [仅 API](webui.md#仅-api) | `--no-web` 关闭网页。CPU 镜像的 `--target api` 还可省去网页文件和 Markdown |
| [一体部署](webui.md#一体部署) | `--web` 或 `web: true`。打开 `http://<host>:<port>/web-ui` |
| [独立网页](webui.md#独立网页) | 用 `requirements-web.txt` 或 `docker/Dockerfile.web` 启动网页宿主，通过[同源代理](webui.md#同源代理)连接现有服务，支持[单独升级与回退](webui.md#升级与回退) |

Vue 3、Naive UI 和样例随包提供，运行时无需 Node.js。可在 `/web-ui` [预览、提交和校对](webui.md#第一次转写)，在 `/web-ui/tasks` 查找任务，在 `/web-ui/stream` 录音或模拟推流，在 `/web-ui/speakers` 管理声纹，在 `/web-ui/docs` 离线查看中英文帮助。只有选用增强解码才从公网下载 ffmpeg-wasm。

> 服务还自带 Swagger UI 交互式接口调试页，地址 `http://<host>:<port>/docs`（FastAPI 自动生成，不受 `--web` 开关控制）。注意：该链接仅在服务运行时有效（在 GitHub 上浏览本文档时无法跳转），且其页面静态资源从公网 CDN 加载，离线环境下无法显示。

## 安全终止

服务支持 `Ctrl+C` 安全退出。按下后会：

1. 停止接收新请求
2. 取消正在处理的 ASR 任务（当前 chunk 完成后立即停止）
3. 关闭工作线程和线程池
4. 清理临时文件
