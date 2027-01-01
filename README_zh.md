<div align="center" markdown="1">

# Qwen3-ASR Service

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg?style=flat-square)](LICENSE) [![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg?style=flat-square&logo=python&logoColor=white)](https://www.python.org/) [![GitHub stars](https://img.shields.io/github/stars/LanceLRQ/qwen3-asr-service?style=flat-square&logo=github)](https://github.com/LanceLRQ/qwen3-asr-service/stargazers) [![Docker Pulls](https://img.shields.io/docker/pulls/lancelrq/qwen3-asr-service?style=flat-square&logo=docker)](https://hub.docker.com/r/lancelrq/qwen3-asr-service) [![Docker Image Size](https://img.shields.io/docker/image-size/lancelrq/qwen3-asr-service/latest?style=flat-square&logo=docker)](https://hub.docker.com/r/lancelrq/qwen3-asr-service) [![Docker Build](https://img.shields.io/github/actions/workflow/status/LanceLRQ/qwen3-asr-service/docker-publish.yml?style=flat-square&logo=githubactions&logoColor=white&label=Docker%20Build)](https://github.com/LanceLRQ/qwen3-asr-service/actions/workflows/docker-publish.yml) [![Powered by Qwen3-ASR](https://img.shields.io/badge/Powered%20by-Qwen3--ASR-ff6a00?style=flat-square)](https://github.com/QwenLM)

**中文** | [English](README.md)

把采访、会议和长录音转成带时间的文字与字幕。可以在浏览器里按说话人筛选、回听和校对，也可以用 HTTP、WebSocket 或 Python 接入自己的应用。服务支持本机 CPU、NVIDIA GPU 和独立部署的识别模型。

[快速开始](#快速开始) · [交给 AI Agent](#交给-ai-agent) · [界面预览](#预览) · [架构图解](docs/architecture.md) · [API v2](docs/api/v2.md) · [文档导航](#文档导航)

</div>

![文件转写工作台，左侧导入或试听合成示例，右侧选择用途、语种和分段时长](docs/images/start.webp)

## 快速开始

已有服务时，直接打开管理员提供的 `/web-ui`。点**查看示例稿**可练习回听、编辑和导出，无需上传录音。点**用示例测试服务**并确认才会创建一条共享任务。

### 交给 AI Agent

[日常使用指南](skills/qwen3-asr-service/references/usage.md) · [查看 SKILL.md](skills/qwen3-asr-service/SKILL.md) · [打开纯文本](https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/skills/qwen3-asr-service/SKILL.md)

**Skill 地址**　可粘贴到支持从 URL 添加技能的客户端。

```text
https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/skills/qwen3-asr-service/SKILL.md
```

**发给 Agent**　复制下面的指令，附上目标主机或已有服务的根地址。

```text
请读取并使用 https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/skills/qwen3-asr-service/SKILL.md
在我指定的目标机上操作，未指定时先问我。已有服务只接入，不重复部署。
如需新装，先检查硬件，选择合适的版本，开启网页和实时转写，仅监听回环地址。
用随包的 review.wav 验证转写，告诉我访问地址、可用功能和启停命令。保留已有数据，不展示密钥。
```

**日常使用**　可以说「用 `$qwen3-asr-service` 连接已有服务，继续转写访谈目录，区分说话人，标注掌声，导出字幕和任务清单」。还可管理已授权的声纹、选择视频音轨、查找历史任务并重新导出。

**离线安装**　打开**快速帮助 → Agent Skill**，复制全文可保留原来的单文件用法。下载完整 ZIP 可获得批量续跑与导出工具，客户端使用 Python 3.10+ 标准库。M4A 等容器需要 FFprobe 检查音轨，视频和选轨需要 FFprobe 和 FFmpeg，截取片段需要 FFmpeg。解压到技能目录，或在仓库根目录执行以下 Codex 示例。已有目录会保留。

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

接入已有服务时可直接说「用 `$qwen3-asr-service` 连接我提供的 `ASR_URL`，把 `meeting.wav` 转成 TXT 和 SRT，检查说话人和词时间，保留任务号。只调用现有服务。」密钥通过受信任的运行环境提供。

### 安装一体服务

在仓库根目录运行 `bash manage.sh`（Linux / macOS）或 `.\manage.ps1`（Windows PowerShell），按向导选择 Docker 或 Python 虚拟环境。具体环境要求和手动安装见[部署指南](docs/deployment.md)。已有 v1 环境升级时请先更新依赖，保留原有配置和数据。

也可以从当前源码构建 CPU 镜像。以下命令需要 Docker，无需显卡。首次启动会下载所需模型，模型和任务数据分别保存在命名卷中。

```bash
docker build -f docker/Dockerfile.cpu -t qwen3-asr:local-cpu .
docker run -d --name qwen-asr -p 127.0.0.1:8765:8765 \
  -v qwen-models:/app/models -v qwen-data:/app/data \
  qwen3-asr:local-cpu --no-config --web --enable-stream --enable-task-store --model-size 0.6b
docker logs --tail 30 qwen-asr
```

需要中文阅读稿时，在上面 `docker run` 的 `--model-size 0.6b` 后追加 `--enable-itn`。示例使用 `--no-config`，会跳过 `config.yaml`。这个 CPU 镜像预装了 ITN 依赖，OpenVINO 不支持场景提示和热词。[查看各后端支持范围](docs/deployment.md#离线转写增强实验性)。

在宿主机上检查就绪状态和实际功能。等 `status` 为 `ready` 后，打开 `http://127.0.0.1:8765/web-ui`。

```bash
curl -fsS http://127.0.0.1:8765/v2/health
curl -fsS http://127.0.0.1:8765/v2/capabilities
```

[Docker 部署](docs/deployment.md#docker-部署)提供已发布镜像、GPU、vLLM、CPU 网关和 Compose 说明。`latest` 系列跟随镜像发布，要使用特定版本，请固定镜像标签或从对应源码构建。只需 API 时用 `--no-web`，已有 ASR 时可[单独安装网页](docs/webui.md#独立网页)。

### 第一次调用 API

在仓库根目录提交附带的英文合成对话。下面使用新建的回环服务。启用鉴权后，为业务请求添加 `-H "Authorization: Bearer $ASR_API_KEY"`。服务使用 remote 模式时，音频片段会发往配置的上游。

```bash
curl -fsS http://127.0.0.1:8765/v2/asr/sync \
  -F file=@asr-service/app/web/assets/example/review.wav -F language=en
```

同步响应直接读取 `full_text` 和 `segments`。若有 `warnings`，按段检查词时间和说话人。长录音用任务接口，保存任务号后续查，避免重复提交。

| 我想做什么 | 入口 | 结果 |
| --- | --- | --- |
| 立即拿到短录音的文字 | [`POST /v2/asr/sync`](docs/api/v2/transcription.md#同步转写) | 直接返回正文，无历史记录，离线名额忙时返回 503 |
| 后台转写、查看进度 | [`POST /v2/asr`](docs/api/v2/transcription.md#提交-asr-任务) | 用 `task_id` 查询 [`GET /v2/tasks/{task_id}`](docs/api/v2/tasks.md)，完成后读取 `result` |
| 边说边看 | [`WS /v2/asr/stream`](docs/api/v2/transcription.md#实时转写) | 根据后端返回临时文字或整句定稿 |
| 在 Python 进程中加载引擎 | [`open_offline()`](docs/development.md#在-python-中调用离线流程) | `transcribe()` 直调或 `submit()` 排队，适合复用一个实例 |

## 特性

| 需求 | 建议选择 |
| --- | --- |
| 本机文件识别 | `standard` 在 CPU 用 OpenVINO，在 CUDA 上用 Transformers。可处理 WAV、MP3、FLAC、M4A 等，按人声切片，再结合停顿、标点和换人位置分句 |
| 专业术语识别（实验性） | 离线转写时，用一句[场景提示和少量热词](docs/api/v2/transcription.md#离线转写增强实验性)辅助识别站名、线路名等专名。支持 standard 的 Transformers 后端和 vLLM |
| 中文阅读稿（实验性） | [选装并启用逆文本规范化（ITN）](docs/deployment.md#选装中文-itn实验性)后，明确选择中文并按需开启。可将「百分之十二点五」显示为「12.5%」，保留原稿和词时间 |
| 句中增量 | [本地 vLLM](docs/vllm-vs-standard.md) 或配置了独立流式上游的 remote。需要实时词时间或说话人时选具备相应能力的 standard |
| 识别模型单独部署 | [remote 网关](docs/architecture.md#模型跑在哪里)保留本地切片、可选对齐和分人，将语音块交给上游识别 |
| 区分说话人 | `--enable-speaker` 生成匿名标签。识别已登记身份还需要[声纹库](docs/api/v2/speakers.md)、鉴权和匹配请求，授权后可回传 `speaker_id` |
| 识别环境声音 | 可选 PANNs 或 YAMNet 标注事件和场景。只需事件时用 [`POST /v2/audio/tag`](docs/api/v2/transcription.md#音频标注) |
| 复用现有客户端 | 可分别启用 [OpenAI 和 DashScope 兼容接口](docs/api/compat.md)，支持文件和实时转写。先核对协议、支持的字段和能力 |

模型和设备在启动时确定。网页可调整本次文件或会话的参数。要了解请求从哪里进入、哪些组件参与、结果为什么有时缺少时间戳，见[项目架构图解](docs/architecture.md)。

## 预览

**文件校对**　时间轴、说话人筛选和导出。图中为随包参考稿，用于体验编辑功能。

![示例稿按 A、B、A 排列，时间轴与稿件详情并排显示](docs/images/offline.webp)

**实时转写**　将同一份合成对话连续播放两遍模拟推流。图中为服务实际返回的定稿、场景得分和词数。匿名说话人标签由模型判断，可能与参考稿不同。

![实时转写工作区展示推流进度、分项得分和会话设置](docs/images/online.webp)

[查看手机界面与操作说明](docs/webui.md#手机上的操作) · [示例录音来源和许可](asr-service/app/web/assets/example/README.md)

## 文档导航

| 文档 | 内容 |
|------|------|
| [部署指南](docs/deployment.md) | 系统要求、Linux / Windows / Docker 部署、三种运行模式、Web UI、安全终止 |
| [Web UI 使用与部署](docs/webui.md) | 第一次转写、校对与导出、独立安装、同源代理、升级与回退 |
| [配置文档](docs/configuration.md) | 启动参数全表、config.yaml 配置文件、环境变量、任务持久化、内置常量 |
| [调优与排错](docs/troubleshooting.md) | 实时 / 离线差异、降噪门控与 VAD 阈值取舍、按内容类型推荐配置、排错速查 |
| [vLLM 与 standard 差异](docs/vllm-vs-standard.md) | vLLM 引擎相对默认 standard 模式的功能差异（选型与升级参考） |
| [API 文档 v2（默认）](docs/api/v2.md) | 离线批处理、健康检查 / 能力查询、实时转写 WebSocket 协议 |
| [API 文档 v1（兼容）](docs/api/v1.md) | 旧客户端兼容说明与版本演进约定 |
| [兼容接口](docs/api/compat.md) | OpenAI、DashScope 文件接口与实时协议的支持范围和差异 |
| [架构说明](docs/architecture.md) | 从请求到模型的三张图、能力来源、分句和代码地图 |
| [开发指南](docs/development.md) | 开发环境、测试、端到端冒烟、单一 schema / 文档 / 兼容层扩展约定 |
| [贡献指南](CONTRIBUTING.md#简体中文) | AI 辅助开发、测试语料、日常 Quick 与发版前 Benchmark |
| [Agent Skill](skills/qwen3-asr-service/SKILL.md) | 安装验收、批量转写、声纹与声音事件、视频字幕和历史任务 |
| [第三方声明](THIRD_PARTY_NOTICES.md) | 内置模型与依赖的许可与署名声明 |

---

如果这个项目对你有帮助，欢迎给 [GitHub 仓库](https://github.com/LanceLRQ/qwen3-asr-service) 和 [Docker Hub](https://hub.docker.com/r/lancelrq/qwen3-asr-service) 点个星，你的支持是项目持续更新的动力！

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=LanceLRQ/qwen3-asr-service&type=Date)](https://www.star-history.com/#LanceLRQ/qwen3-asr-service&Date)
