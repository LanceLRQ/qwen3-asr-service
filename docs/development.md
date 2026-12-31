# 开发指南

**中文** | [English](development_EN.md)

先看[贡献指南](../CONTRIBUTING.md#简体中文)，了解 AI 辅助开发、测试数据和 PR 验证要求。本文介绍开发环境、测试和发布流程。请求链路见[架构说明](architecture.md)，参数见[配置文档](configuration.md)。

## 在 Python 中调用离线流程

在 `asr-service/` 目录使用与配置匹配的 Python 环境运行[示例](../asr-service/examples/offline.py)。默认直接转写，`--task` 提交任务并等待，等待时按 Ctrl+C 可请求取消。

```bash
python -m examples.offline short.wav --config config.yaml --language zh
python -m examples.offline meeting.wav --config config.yaml --task
```

每个进程使用一份配置，调用一次 `open_offline`，多份文件复用同一组引擎。上下文退出时释放资源。选择执行方式与音频长度无关。

| 执行方式 | Python | 原生 HTTP | 成功返回 |
|---|---|---|---|
| 直接转写 | `service.transcribe` | [`POST /v2/asr/sync`](api/v2/transcription.md#同步转写) | [转写结果](api/v2/tasks.md#结果结构)，无任务记录 |
| 提交任务 | `service.submit` | [`POST /v2/asr`](api/v2/transcription.md#提交-asr-任务) | Python 返回编号，HTTP 返回含 `task_id` 的对象，完成后读取 `result` |

```python
from app.offline import open_offline

with open_offline(["--config", "config.yaml"]) as service:
    print(service.capabilities)
    result = service.transcribe("short.wav", language="zh", with_words=True)
    print(result["full_text"], result.get("warnings", []))

    task_id = service.submit("meeting.wav", language="zh-CN", diarize=True)
    print(service.tasks.get_task(task_id)["progress"])
    task = service.tasks.wait_done(task_id, timeout=60)
    if task is None:  # 示例策略：等待一分钟后主动请求取消
        service.tasks.cancel_task(task_id)
        task = service.tasks.wait_done(task_id, timeout=60)
    if task is not None:
        print(task["status"], task["result"], task["error"])
```

直接转写无需启动 HTTP 服务、任务线程或任务库。首次提交任务或访问 `service.tasks` 时启动任务管理器，持久化沿用 `enable_task_store`。如果另一个服务进程正在使用任务库，请为本进程配置独立的 `task_db_path`，避免启动清理将对方未完成的任务标为失败。

`wait_done` 等待超时返回 `None`，任务继续执行。`cancel_task` 返回请求取消前的状态，正在执行的推理可能仍在收尾。保留原文件至处理结束，成功、失败或取消均由调用方管理原文件。

两个方法的第一个参数是文件路径，其余参数按[原生表单](api/v2/transcription.md#提交-asr-任务)的同名关键字传入。`zh`、`zh-CN`、`Chinese` 等价。省略 `with_words`、`with_punc` 或 `diarize` 时沿用配置，显式传 `True` 或 `False` 请求开启或关闭。`max_segment` 取 1–30 的整数，两个声纹阈值均为 0–1。检查 `warnings` 了解未生效的选项。

直接调用和队列任务共享一个离线推理名额。名额占用时，`transcribe` 抛出 `app.runtime.offline.OfflineBusy`。需要排队时显式调用 `submit`。在事件循环中可把阻塞调用交给线程，保持 `service` 打开直至调用完成。

```python
import asyncio

async def transcribe_clip(service, path):
    return await asyncio.to_thread(service.transcribe, path, language="zh")
```

等待任务同样可以使用 `await asyncio.to_thread(service.tasks.wait_done, task_id, timeout=60)`。`transcribe` 还可接收 `progress_callback` 和 `cancelled` 回调。自定义引擎仍可使用 `ASRPipeline.run`（standard、remote）或 `run_vllm_offline`（本地 vLLM）。这些入口属于项目内部接口。

离线后端为每个输入返回 `ASRResult`，携带片段标识、文本、可选语言和可选的 `WordTime`。词时间以秒计，从该片段起点算起。后端负责转换供应方响应，并显式声明离线、批处理、词时间及实时增量能力。流程层将时间换算为全局秒数，协议层负责输出单位。查询 `GET /v2/capabilities` 的 `word_timestamps` 可获知当前组合的离线词时间能力。远端模式可用 `--remote-enable-align` 加载独立本地对齐器，单次请求可用 `with_words=false` 跳过对齐。

远端读取顶层 `language` 和 `words[].word/start/end`，按提交片段起点校验秒数。词表格式错误仅丢弃该块词时间。语种依次取有效的结构化字段、Qwen 前缀和请求提示。不能根据数值大小猜测单位。

离线 VAD 的 `detect(path)` 返回毫秒区间。`create_session` 共享适配器推理锁，每个会话独立维护状态。`feed` 和 `flush` 产生毫秒边界事件，`close` 释放状态。标点适配器的 `restore(text)` 应保留正文。说话人引擎的 `embed_windows` 接收 16 kHz 单声道音频和以秒为单位的滑窗。聚类后用 `label_for(start, end)` 按秒查询标签。

选择调用方式时可对照[架构说明](architecture.md#同一份录音的四种调用方式)，请求字段及返回结构见 [API v2](api/v2.md)。

### Python 离线转写增强

在 `asr-service/` 下准备中文录音 `call.wav`，按[部署指南](deployment.md#选装中文-itn实验性)安装 ITN 依赖。将下面的示例保存为同目录下的 `transcribe_call.py`，在支持提示的后端运行 `python transcribe_call.py`。`transcribe()` 和 `submit()` 接受相同的增强参数，热词传字符串列表。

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

用 `service.capabilities["features"]` [检查可用选项](api/v2/basics.md#按模式选择能力)。OpenVINO 和 remote 可省略 `context` 和 `hotwords`，只请求阅读稿。只用提示时可省去 `--enable-itn` 和 `with_itn`，无需安装 ITN。`full_text` 保留原稿，只有[命中规则](api/v2/transcription.md#中文-itn-的改写范围)的段才有 `display_text`。

## 目录

- [1. 开发环境](#1-开发环境)
- [2. 依赖分层](#2-依赖分层)
- [3. 运行测试](#3-运行测试)
- [4. 端到端冒烟（E2E）](#4-端到端冒烟e2e)
- [5. 关键开发约定](#5-关键开发约定)
  - [5.1 启动参数：单一 schema](#51-启动参数单一-schema)
  - [5.2 文档](#52-文档)
  - [5.3 兼容接口扩展](#53-兼容接口扩展)
  - [5.4 实时 WebSocket](#54-实时-websocket)
- [6. 本地起服务调试](#6-本地起服务调试)
- [7. 提交约定](#7-提交约定)
- [8. 发布与镜像构建](#8-发布与镜像构建)

---

## 1. 开发环境

- 以下开发环境使用 **Python 3.12**。Linux 和 Windows 安装脚本会检查 3.12，macOS 的版本选择见[系统要求](deployment.md#系统要求)。
- 建议虚拟环境：

```bash
cd asr-service
python3.12 -m venv venv
venv/bin/python -m pip install -r requirements.txt        # 运行期
venv/bin/python -m pip install -r requirements-test.txt   # 测试
```

> 模型首次启动按需自动下载（ModelScope/HuggingFace），见 [部署指南](deployment.md)。

## 2. 依赖分层

| 文件 | 用途 | 是否进运行期镜像 |
|------|------|----------------|
| `requirements-api.txt`、`requirements-api-cpu.txt`、`requirements-api-vllm.txt` | 普通、CPU、vLLM 的服务端依赖，未声明 Markdown | 按引擎选 |
| `requirements.txt`、`requirements-cpu.txt`、`requirements-vllm.txt` | 引用对应 API 清单并安装 Markdown | 默认一体镜像 |
| `requirements-web.txt` | 独立网页宿主，仅 FastAPI、Uvicorn、Markdown | 独立网页镜像 |
| `requirements-itn.txt` | 离线中文 ITN 规则及运行库，源码按需安装 | 标准 GPU 和 CPU 镜像预装，默认关闭 |
| `requirements-test.txt` | 单元测试（pytest 系 + httpx） | ❌ 仅 CI/开发 |
| `scripts/e2e/requirements.txt` | 端到端冒烟独立环境（含官方 SDK） | ❌ 仅手动 E2E |

服务运行依赖加到对应 API 清单，仅测试用的加到 `requirements-test.txt`。网页包只通过公开 HTTP 和 WebSocket 接口访问业务功能。主服务仅在启用网页时导入挂载函数。镜像目标及代理见[网页部署](webui.md#部署方式)。

## 3. 运行测试

在目标环境运行[离线示例](../asr-service/examples/offline.py)或[网关客户端](../asr-service/examples/gateway.py)时，请对照 `GET /v2/capabilities` 和实际结果。检查 `warnings`，再逐段核对时间和说话人。

```bash
cd asr-service
venv/bin/python -m pytest tests/unit -q              # 全部单元测试
venv/bin/python -m pytest tests/unit/api -q --no-cov # 单目录、关掉覆盖率
venv/bin/python -m pytest tests/unit/api/test_compat_openai.py::test_json_default
```

未安装 `wetext` 时，pytest 会跳过依赖真实中文规则的用例。验收离线转写增强时，在 `asr-service/` 的开发环境中运行以下命令，确认 `-rs` 的摘要中没有因缺少 `wetext` 而跳过的用例。

```bash
venv/bin/python -m pip install -r requirements-test.txt -r requirements-itn.txt
venv/bin/python -m pip check
venv/bin/python -m pytest -q -rs --no-cov tests/unit/pipeline/test_enhancements.py tests/unit/runtime/test_vllm_offline.py
```

**单元测试约定**（见 `tests/conftest.py`）：

- **不修改源代码**：只通过 mock / monkeypatch / 依赖注入（`init_routes`/`init_compat` 等）验证。
- **不加载真实模型、不触网、无长等待**：重模型/网络一律 mock。
- HTTP 路由用 `make_client`（TestClient + 注入假 TaskManager），任务用 `tm_factory`，音频用 `make_wav`（静音 WAV）。
- 改了 `ARG_SPECS`（启动参数）务必同步 `tests/unit/utils/test_arg_schema.py` 的 `LEGACY_DEFAULTS` 快照。

> 测试经 `TestClient`（ASGI 直连）不经真实 uvicorn HTTP/WS 栈——所以单测全绿不代表真 socket 一定通（见 §6 代理坑）。真实链路用 §4 的 E2E 验证。

### 固定语料回归

日常跑 **Quick**，发版前跑 **Benchmark**。语料、缓存、运行条件和报告对比见[贡献指南](../CONTRIBUTING.md#运行和对比)。接口一致性和故障注入继续使用[工程回归](baselines/README.md#当前分支回归)。以下命令从仓库根目录执行。

```bash
asr-service/venv/bin/python -B -m unittest discover -s docs/baselines/corpus -v
asr-service/venv/bin/python docs/baselines/corpus/run.py quick --prepare-only
```

准备阶段只校验输入。实际推理用 [standard GPU 脚本或已有 v2 服务](baselines/README.md#固定语料回归)。每个后端与自己的通过基线对比。命令成功后仍要检查 `warnings` 和跳过的项目。

## 4. 端到端冒烟（E2E）

`scripts/e2e/` 提供独立 venv 的一键冒烟，用真实客户端连服务，验证 `/compat/*` 与上游 SDK/协议契约对齐（单测 mock 覆盖不到的「SDK 实际字段/编码、WS 握手」）。

```bash
cd asr-service/scripts/e2e
./run.sh                                              # 一键 mock 测试（无需真模型）
./run.sh --base-url http://127.0.0.1:8765 --api-key sk-xxx   # 改测真实服务
./run.sh --list                                       # 列出所有 check
```

- 首次运行自动建 `.venv`（已 gitignore）并装 `requirements.txt`。
- 默认起 **mock 服务**（`mock_server.py`：复用项目 compat 代码 + 固定结果，免真模型），验证端点路由 / SDK 字段对齐 / WS 握手 / SSE / 错误码 / DashScope 下载链路；转写文本是 mock 固定值。
- 离线走官方 SDK（openai / dashscope），实时走裸 WebSocket。详见 [scripts/e2e/README.md](../asr-service/scripts/e2e/README.md)。

## 5. 关键开发约定

### 5.1 启动参数：单一 schema

所有启动参数在 `app/utils/arg_schema.py` 的 `ARG_SPECS` **一处定义**，同时驱动 argparse、配置文件校验与 `config.example.yaml`（避免 CLI / 文件 / 示例三处漂移）。新增参数：

1. 在 `ARG_SPECS` 加一条 `ArgSpec`（含 `group` 分组，勿留默认「其他」）。
2. 仅在装配阶段使用的参数（如 `enable_itn`）直接读取合并后的 `args`。运行时需要共享的配置在 `app/config.py` 声明默认值，由 `app/utils/config_file.py:apply_runtime_config` 写入 `cfg.*`。
3. 在 `config.example.yaml` 增注释示例。
4. 同步 `tests/unit/utils/test_arg_schema.py` 的 `LEGACY_DEFAULTS`。

> argparse 一律 `default=SUPPRESS`，实义默认值收敛到 schema——这是配置覆盖优先级（默认 < 环境变量 < 配置文件 < CLI）的根基。

### 5.2 文档

- `docs/` 下的公开页面用中文基名，英文版加 `_EN.md` 后缀。根目录的 `CONTRIBUTING.md` 为中英合一，英文在前。
- 网页帮助扫描两个 README 和 `docs`、`docs/api`、`docs/api/v2`、`docs/api/compat` 直接包含的 Markdown。在 `app/web/docs_site.py` 的 `_NAV_ORDER` 和 `_NAV_TITLES` 设置导航顺序和短标题，随包媒体同步到 `docker/Dockerfile.web`。
- 主页的 Agent Skill 指令来自对应语言的 README，全文取自仓库根目录的 `skills/qwen3-asr-service/SKILL.md`。修改时保留地址和指令两个独立的 `text` 代码块。`/web-ui/skill.zip` 只导出 `SKILL.md`、`scripts/asr.py`、`references/usage.md` 和 `references/usage_EN.md`，四个网页镜像都用显式 COPY。修改客户端后，在仓库根目录运行 `python3 -ISB -m unittest discover -s skills/qwen3-asr-service/tests -v`。测试使用回环接口和合成音频。多音轨和视频用例需要 FFmpeg 和 FFprobe。

### 5.3 兼容接口扩展

OpenAI / DashScope 兼容层在 `app/api/compat/`（对外契约见 [兼容接口](api/compat.md)）：

| 模块 | 职责 |
|------|------|
| `mappers.py` | result/final ↔ 上游格式（**纯函数**，单测主战场；注意秒/毫秒单位红线） |
| `errors.py` | OpenAI / DashScope 错误信封，按**异常类型**分派（不污染 v2 的 `{detail}`） |
| `openai_routes.py` / `dashscope_routes.py` | HTTP 控制器 + 路由工厂 |
| `openai_ws_routes.py` / `dashscope_ws_routes.py` | 实时 adapter（见 §5.4） |
| `fetch.py` | DashScope file_urls 服务端下载（SSRF 防护，`trust_env=False` 防代理绕过） |
| `__init__.py` | `init_compat` 依赖注入 |

约定：**复用优先**（鉴权用 `routes.api_key_matches`、落盘复用 `ALLOWED_EXTENSIONS`/`UPLOAD_CHUNK_SIZE`、离线复用 `TaskManager`）；映射逻辑放纯函数便于单测；不支持的上游能力**诚实降级**（忽略+日志 / 501 / 占位并文档标注），绝不静默伪造。

### 5.4 实时 WebSocket

实时兼容复用共享骨架 `app/api/compat/ws_bridge.py`（`run_compat_ws`）：鉴权 / acquire 准入 / 收发解耦 / 帧大小·积压上限 / 会话超时 / 连接复用 / release 集中一处，协议差异收进**每连接一个的 adapter**（鸭子接口：`on_open`/`classify`/`on_configured`/`translate_finals`/`translate_error`/`on_finish` + `reusable`）。新增一种上游实时协议 = 写一个 adapter + 路由工厂，不动骨架；v2 的 `ws_routes.py` 是稳定端点，**不侵入**。

## 6. 本地起服务调试

启动前在当前终端设置临时测试密钥 `ASR_API_KEY`。

```bash
cd asr-service
venv/bin/python -m app.main --host 127.0.0.1 --web --enable-stream \
  --enable-openai-api --enable-dashscope-api --api-key "$ASR_API_KEY"
```

- `--web` 挂载 `/web-ui`、`/web-ui/stream`、`/web-ui/speakers` 和 `/web-ui/docs`。
- 兼容实时 WebSocket 在 standard 模式需开启流式，vLLM 随兼容开关挂载。仅当隔离测试需要 DashScope 从内网地址下载音频时，才加 `--compat-fetch-allow-private`。

> ⚠️ **HTTP 代理坑**：若环境设了 `http_proxy`/`all_proxy`，客户端访问 `127.0.0.1` 会被代理拦截（表现为 503 / WebSocket 握手失败）。本地连本地服务务必绕过：`export NO_PROXY=127.0.0.1,localhost`（E2E 工具已内置绕过）。

## 7. 提交约定

- 从默认分支切 feature 分支开发；提交信息用 Conventional Commits 前缀（`feat`/`fix`/`test`/`docs`…），正文中文。
- `git add` 与 `git commit` **分开执行**（避免 index.lock）。
- 改代码先跑相关单测；改了对外契约同步更新 `docs/api/` 文档与文档中心注册。

## 8. 发布与镜像构建

Web UI 版本在 `asr-service/app/web/version.py`。发布网页时更新 `WEB_UI_VERSION`，前端资源改动后从仓库根目录刷新 `ASSET_VERSION` 的 16 位摘要，再做静态检查。Node.js 只用于开发。浏览器和镜像验收另行执行，见[网页检查说明](../asr-service/tests/webui/README.md)与[升级与回退](webui.md#升级与回退)。

```bash
npm ci --ignore-scripts --prefix asr-service/tests/webui
npm run stamp --prefix asr-service/tests/webui
npm run check --prefix asr-service/tests/webui
```

镜像发布由 GitHub Actions 自动完成：推送 `vX.Y.Z` 形式的 git tag 即触发 `.github/workflows/docker-publish.yml`，并行构建并推送三种变体到 Docker Hub。

```bash
git tag v2.0.1
git push origin v2.0.1
# → lancelrq/qwen3-asr-service:2.0.1 / 2.0.1-cpu / 2.0.1-vllm + 对应 latest 系列
```

| 变体 | Dockerfile | 平台 | 产出 tag |
|------|-----------|------|---------|
| GPU | `docker/Dockerfile` | linux/amd64 | `X.Y.Z` + `latest` |
| CPU | `docker/Dockerfile.cpu` | linux/amd64, linux/arm64 | `X.Y.Z-cpu` + `latest-cpu` |
| vLLM | `docker/Dockerfile.vllm` | linux/amd64 | `X.Y.Z-vllm` + `latest-vllm` |

- 发布镜像时，CI 去掉 Git 标签的 `v` 前缀，通过 `--build-arg APP_VERSION` 写入版本号。`main.py` 读取该变量，写入 `/openapi.json` 的 `info.version`。本地手工构建镜像默认为 `dev`，直接运行源码时默认为 `2.5.0`。
- **首次发版前置**：需在仓库 **Settings → Secrets and variables → Actions** 配置 `DOCKERHUB_USERNAME` 与 `DOCKERHUB_TOKEN`（Docker Hub Access Token，权限 Read & Write），否则登录步骤失败。
- **本地手工构建**：仍可用 `bash docker/build.sh` 交互式构建单个变体（已同步注入 `APP_VERSION`）；CI 无 GPU，GPU 镜像的运行验证需本地有卡环境。
