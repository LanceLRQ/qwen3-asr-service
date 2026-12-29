# Qwen3-ASR Service 部署指南

**中文** | [English](deployment_EN.md)

接入独立部署的 Qwen3-ASR HTTP 服务，见[远端离线部署与验证](baselines/s2-remote/README.md)。

远端整句实时可复用同一配置，在服务启动命令后加 `--enable-stream`，按客户端需要添加 `--enable-openai-api` 或 `--enable-dashscope-api`。本地 VAD 切出语音段后，上游逐段转写。客户端在结束时发送协议规定的结束信号以接收尾句。

远端整句模式的词级对齐和说话人标注仅用于离线任务；实时会话的能力见 `GET /v2/capabilities` 中的 `stream`。三种实时协议的延迟与断连实测见[实时验收](baselines/s4-realtime/README.md)。替换识别模型的配置和结果见 [PocketSphinx 英文离线验收](baselines/s4-second-model/README.md)。

### 远端增量部署与验收矩阵

在上游 Qwen ASR 环境运行 `qwen-asr-demo-streaming --host 127.0.0.1 --port 8000`。网关保留离线 API 基址和模型配置，加上 `--enable-stream --remote-stream-url http://127.0.0.1:8000`。分机部署时填写网关可访问的 demo 地址，只填 origin，省略 API 路径。原生和兼容端点共享一个实时会话名额，每个 demo 实例应专供一个网关进程使用。

客户端通过 `/compat/dashscope/api-ws/v1/realtime` 接入 Qwen 实时协议。网关通过 `/api/start`、`/api/chunk` 和 `/api/finish` 调用独立的 HTTP demo。该上游仅自动识别语种，请在可信网络部署。见[四协议验收步骤](baselines/s7-acceptance/realtime.md)。

| remote 网关配置 | 预期 `stream.backend` | 验收项 |
|---|---|---|
| 关闭实时，demo 地址可填可不填 | `null` | 离线请求使用 `remote_base_url`。 |
| 开启实时，省略 demo 地址 | `vad-offline` | 每个 VAD 段返回一个 final。 |
| 开启实时，提供 demo 地址 | `remote-qwen-streaming` | 原生先返回 partial，再返回 final。核对 `partial_results=true`、`max_sessions=1`，实时词时间和说话人标注均关闭。 |

按需打开两个兼容开关，在 `GET /v2/capabilities` 核对 `compat.realtime_protocols`、`compat.realtime_partial` 和 `stream.language_hint`。保持第一条连接时，第二条并发连接应被拒绝；关闭第一条后，新连接应能接入。三个配置下均应能通过独立的离线上游完成离线转写。

实测上游版本、三种协议的逐事件记录和积压实验见[远端增量验收](baselines/s4-upstream/README.md)。 独立 demo 刚启动时，首条增量可能晚于句末。只在完成有声预热后按句中增量验收，见 [S7 冷热对照](baselines/s7-acceptance/README.md)。

## 目录

- [系统要求](#系统要求)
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

- Python 3.10+
- ffmpeg（必须）
- NVIDIA GPU + CUDA 12.1+（GPU 模式需要）
- OpenVINO >= 2024.0（CPU 模式需要，pip install 自动安装）

```bash
# 安装 ffmpeg (Ubuntu/Debian)
apt install ffmpeg

# 确认 GPU 环境（可选）
nvidia-smi
```

### GPU 模式 PyTorch 版本要求

| CUDA 版本 | PyTorch 版本 |
|-----------|-------------|
| CUDA 12.4 | `torch==2.6.0+cu124` |
| CUDA 12.1 | `torch==2.5.1+cu121` |

安装示例（CUDA 12.4）：

```bash
pip install torch==2.6.0+cu124 torchaudio==2.6.0+cu124 --index-url https://download.pytorch.org/whl/cu124
```

> 注意：`qwen-asr` 需要 PyTorch 2.6+ 或 2.5.1+cu121，`funasr==1.3.1` 才能正常工作。

## Linux 部署

### 1. 初始化环境

```bash
cd asr-service
bash setup.sh
```

### 2. 启动服务

```bash
# 默认模式（自动检测显存选择模型；首次启动自动生成 config.yaml 并下载模型）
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

设置 API 密钥后，所有接口（除 `/health`、`/capabilities` 外）需要携带 Bearer Token：

```bash
# 通过启动参数设置
bash start.sh --api-key sk-your-key-here

# 或通过环境变量设置
export ASR_API_KEY=sk-your-key-here
bash start.sh

# 或写入 config.yaml 的 api_key 键（注意该文件勿提交版本库）
```

调用方式见 [API 文档 · 认证](api/v2/basics.md#认证)。

## Docker 部署

### 使用预构建镜像

```bash
# 拉取镜像
docker pull lancelrq/qwen3-asr-service:latest

# 启动容器（GPU 模式）
docker run -d --gpus all \
  -p 8765:8765 \
  -v ./asr-service/models:/app/models \
  -v ./asr-service/logs:/app/logs \
  -v ./asr-service/data:/app/data \
  --name qwen3-asr-service \
  lancelrq/qwen3-asr-service:latest \
  --model-size 0.6b --device auto --web
```

`/app/data` 存放任务持久化库 `tasks.db` 与声纹库 `speakers.db`，挂出以跨容器重建保留（compose 已默认挂载）。CPU / ARM64 镜像（`latest-cpu` / `latest-arm64`）与更多数据卷说明见 [Docker Hub 页面](https://hub.docker.com/r/lancelrq/qwen3-asr-service)。

### 使用 docker-compose

```bash
# 直接启动（使用 docker/docker-compose.yml 中的默认配置）
docker compose -f docker/docker-compose.yml up -d

# 停止
docker compose -f docker/docker-compose.yml down
```

`docker/docker-compose.yml` 中可配置启动参数、API 密钥、端口映射等，详见文件内注释。CPU 版编排见 `docker/docker-compose.cpu.yml`。

### CPU 网关接独立文件转写服务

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

`run` 用于隔离验证，长期运行请改为持久目录，保留其中的配置、模型、日志和数据。等待服务就绪后核对版本、`device=cpu`、`asr_backend=remote`、`stream.backend=vad-offline`。用[三种调用示例](api/v2/transcription.md)验证有声返回。Compose 未指定镜像时仍默认使用发布的 `latest-cpu`，验收须保留显式镜像名。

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

[复现实验和验收范围](baselines/s7-acceptance/README.md) · [昇腾待联调清单](baselines/s7-acceptance/ascend.md)

### vLLM 原生流式镜像（独立）

vLLM 模式（路线 A，逐句 partial→final 渐进流式 + 与 standard 同契约的离线 `/v2/asr`）为 **GPU 专用的独立镜像**，基于 vLLM 官方镜像 `vllm/vllm-openai` 派生，不与默认镜像合并——standard 用户不下载 vLLM 重型 CUDA kernels，vllm 用户不下载 OpenVINO/funasr。能力差异（含离线分段/标点/说话人的取舍）与参数见 [配置文档：vLLM 原生流式模式](configuration.md#vllm-原生流式模式路线-a)。

```bash
# 启动（独立端口 8766，与 standard asr 8765 并存）
docker compose -f docker/docker-compose.vllm.yml up -d

# 停止
docker compose -f docker/docker-compose.vllm.yml down

# 本地构建 vLLM 镜像（build.sh 选项 4）
bash docker/build.sh   # 选择 "4) vLLM"
```

> vLLM 引擎在独立 EngineCore 子进程持有 GPU，服务固定单 worker（容器内 PID 1 收割子进程）。模型用 HF 全精度 `models/asr/0.6b`/`1.7b`（与 standard 共用 `models/` 挂载）。
>
> **离线词级时间戳 / 说话人所需模型**：`--vllm-enable-align`（默认开）需对齐器 `models/asr/aligner`（Qwen3-ForcedAligner，HF 直拉）；`--enable-speaker` 需声纹模型 `models/speaker/campplus`（CAM++，仅 ModelScope 提供）——`requirements-vllm.txt` 已含 `modelscope` 兜底自动下载，生产建议预挂该目录以免运行时联网。说话人聚类依赖 `scipy`/`scikit-learn`（同已含）。
>
> ⚠️ **长音频对齐 OOM**：ForcedAligner 在主进程加载，显存**不计入 `--gpu-memory-utilization`**（该参数只约束 vLLM EngineCore 子进程）。`transcribe` 内部按 ≤180s 切块，但默认把一个文件的**全部块一次性**喂对齐器前向——长音频（如 30 分钟）激活叠加报 `CUDA out of memory`（短音频只 1 块、不受影响）。对策（按推荐序）：① `--vllm-infer-batch-size`（默认已改为 4）逐批对齐、峰值显存随批大小下降，长音频仍 OOM 则降到 1；② `--vllm-align-device cpu`（对齐器移 CPU，无 GPU 争用，较慢）；③ 降 `--gpu-memory-utilization` 留更多余量；④ `--no-vllm-align`。详见[配置文档](configuration.md#vllm-原生流式模式路线-a)。

> **兼容接口（OpenAI/DashScope）与离线说话人**：vLLM 模式同样支持 `--enable-openai-api`/`--enable-dashscope-api`（离线 + 实时 WS）与 `--enable-speaker`/`--enable-speaker-db`（离线说话人分离/识别，CAM++，语音区间用能量 VAD，弱于 standard 的 FSMN）。与 standard 的关键差异——vLLM 流式恒开，**实时兼容随兼容开关自动挂载、无需 `--enable-stream`**，且实时支持逐字增量（DashScope 中间结果干净直发 / OpenAI delta best-effort）。本地启动用独立环境（非默认 venv）：`venv-vllm/bin/python -m app.main --serve-mode vllm …`（Docker 已由上面的 compose 封装；vLLM 必 CUDA，非 GPU 设备直接退出）。能力与协议详见[兼容接口文档](api/compat.md)。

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

```bash
curl http://127.0.0.1:8765/v2/health
```

响应示例（GPU 模式）：

```json
{
  "status": "ready",
  "device": "cuda",
  "model_size": "0.6b",
  "align_enabled": true,
  "punc_enabled": true,
  "asr_backend": "qwen_asr",
  "vad_backend": "pytorch",
  "punc_backend": "pytorch"
}
```

CPU 模式下 `asr_backend` 为 `openvino`、`vad_backend`/`punc_backend` 为 `onnx`。完整字段说明见 [API 文档 · 健康检查](api/v2/basics.md#健康检查)。

## 三种运行模式

| | GPU 全功能 | GPU 轻量 | CPU (OpenVINO) |
|--|-----------|---------|---------|
| ASR | Qwen3-ASR + CUDA | Qwen3-ASR + CUDA | **OpenVINO INT8** |
| 推理框架 | PyTorch (transformers) | PyTorch (transformers) | **OpenVINO (纯 NumPy 预处理)** |
| 对齐 | ForcedAligner | **关闭** | **强制关闭** |
| VAD | FSMN-VAD (PyTorch) | FSMN-VAD (PyTorch) | FSMN-VAD (**ONNX**) |
| 标点 | CT-Transformer (PyTorch) | CT-Transformer (PyTorch) | CT-Transformer (**ONNX**) |
| 时间戳 | 单词级 | 句子级 | 句子级 |
| 显存需求 | ~6-8GB | ~2-3GB | 无需 GPU，内存 ~4-6GB |
| 模型来源 | ModelScope / HuggingFace | ModelScope / HuggingFace | **HuggingFace** |

> `--device auto` 时，服务根据显存自动选择：>=6GB 用 1.7B，4-6GB 用 0.6B，<4GB 强制关闭对齐，无 GPU 回退 CPU（OpenVINO）。

## CPU 模式说明

本节只适用于本地 standard 模式。CPU 网关的远端转写和可选对齐见上方部署说明。

- **INT8 量化模型**：相比 FP32 大幅减少内存占用和计算量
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

Vue 3、Naive UI 和样例随包提供，运行时无需 Node.js。可在 `/web-ui` [预览、提交和校对](webui.md#第一次转写)，在 `/web-ui/stream` 录音或模拟推流，在 `/web-ui/speakers` 管理声纹，在 `/web-ui/docs` 离线查看中英文帮助。只有选用增强解码才从公网下载 ffmpeg-wasm。

> 服务还自带 Swagger UI 交互式接口调试页，地址 `http://<host>:<port>/docs`（FastAPI 自动生成，不受 `--web` 开关控制）。注意：该链接仅在服务运行时有效（在 GitHub 上浏览本文档时无法跳转），且其页面静态资源从公网 CDN 加载，离线环境下无法显示。

## 安全终止

服务支持 `Ctrl+C` 安全退出。按下后会：

1. 停止接收新请求
2. 取消正在处理的 ASR 任务（当前 chunk 完成后立即停止）
3. 关闭工作线程和线程池
4. 清理临时文件
