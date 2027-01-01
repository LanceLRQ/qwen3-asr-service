# Web UI 使用与部署

**中文** | [English](webui_EN.md)

已有服务时，打开管理员提供的 `/web-ui`。首次安装请先[选择部署方式](#部署方式)。网页、实时转写和声纹库分别启用，页面会按服务能力提供选项。

## 工作台导览

![文件转写页的导入区域、示例录音与参数设置](images/start.webp)

| 页面 | 常用操作 | 离开页面前 |
| --- | --- | --- |
| `/web-ui` 文件转写 | 导入文件、调参数、查看上传速度和处理进度、回听校对 | 下载需要保留的校对稿 |
| `/web-ui/tasks` 任务队列 | 按文件名或状态查找、翻页、重新打开任务 | 保存任务号，删除共享记录前核对留存策略 |
| `/web-ui/stream` 实时转写 | 麦克风录音或文件模拟、查看定稿、按场次校对 | 等待最后一句并导出 |
| `/web-ui/speakers` 说话人库 | 验证密钥后管理经授权的声纹 | 确认登记对象，本稿改名仅影响当前稿件 |
| `/web-ui/docs` 帮助与接入 | 查阅双语指南、架构图和接口说明 | 交互调试可使用 API 服务的 `/docs` |

**上传完成后还要等待识别。** 上传阶段由浏览器统计已发送的字节数和速度。提交后，排队状态和处理进度来自服务端。上传达到 100% 时，模型可能尚未开始推理。

## 通过 Agent 接入

打开帮助与接入的**快速帮助**，在 **Agent Skill** 中复制指令或地址。没有外网时，选择**全文**复制随包的 `SKILL.md`。将目标主机或已有服务地址告诉 Agent，密钥通过受信任的环境变量提供。

选择**指令**后，用下拉菜单切换安装验收、批量转写、声纹管理、声音事件、视频字幕和历史任务。复制日常指令后补上获准使用的文件或任务号。复制指令本身不会上传文件。

**下载完整 Skill（ZIP）** 从当前网页宿主取得 `SKILL.md`、`scripts/asr.py` 和[中英文使用手册](../skills/qwen3-asr-service/references/usage.md)。解压到 Agent 技能目录即可。仅装有 `SKILL.md` 时依然支持复制全文。用 `--preview` 在本地核对批次，用 `--resume` 续查任务。共享声纹登记、追加样本和删除前需确认对象与授权。

## 第一次转写

1. 在**示例录音**里试听随包的 10 秒合成对话，拖动波形定位。点击**查看示例稿**练习回听和校对。预览读取固定稿件，不提交任务。**用示例测试服务**会在确认后上传录音并创建一条共享任务。
2. 如需鉴权，点 **API Key** 填入密钥。默认只在当前标签页保存。勾选设备记忆会在浏览器明文保存，共用设备请勿勾选。升级时可把旧密钥移到当前标签页或清除。
3. 在**转写设置**中选用途、语种和分段时长。可先设置再**选择音频**，也可导入后调整。选**服务默认**会省略对应字段。试听并核对上传与留存策略后，点**开始转写**。多选文件共用设置，依次上传。服务可能把录音转交上游，提交前请确认授权。暂停后续上传不影响已提交任务。
4. 有原音频和分段时间时，拖动分段时间轴可定位。点击句子回听，用编辑按钮、双击或 F2 校对。选择原稿或校对稿下载 TXT、SRT、VTT。批量打包不含本地校对，原始 JSON 可能包含文件名和身份信息。**校对和本稿改名只保留在页面，刷新或离开前请下载**。

**转写增强（实验性）** 只显示当前服务支持的选项。仅标注声音事件或三项能力都不可用时，整个区域会隐藏。按 CPU 快速开始部署的 OpenVINO 不显示场景和热词。要使用中文阅读稿，请先在服务端[启用 ITN](deployment.md#选装中文-itn实验性)。可通过[能力查询](api/v2/basics.md#按模式选择能力)核对。

**场景和热词。** 可以只写一句场景描述，也可以只填容易听错的术语，每行一个。识别「差动保护动作」时，建议只填「差动保护」。把整句拆成热词容易触发撤去提示后的重试。同批文件共用场景和热词，移除本批最后一个草稿时会清空这两项。

**中文阅读稿。** 先将语种选为中文，勾选**逆文本规范化（ITN）**，再开始转写。只有[命中规则](api/v2/transcription.md#中文-itn-的改写范围)时才显示**阅读稿**，并默认选中。改写段按句回听，切换到**原稿**恢复原词定位。切换版本不会撤销识别提示。要比较热词的效果，清空热词后重新转写同一录音。

搜索、复制、文本和字幕导出跟随所选版本。校对从原稿开始，人工修改优先。原始 JSON 始终保留服务端响应。

在稿件列表中点**筛选**可按说话人查看或隐藏事件和场景。时间排序和筛选只影响阅读，导出仍保留全部片段和原顺序。说话人统计在**识别详情**里，手机上先点**详情与导出**。

**原始 JSON** 支持文本和树形两种视图。**复制 JSON** 始终复制完整原始结果，不包含本地校对。分享前请检查文件名和身份信息。

桌面上将指针移到左上角的波形标志，点击即可收起或展开侧栏。文件区与设置区可以分别滚动。手机上点标题旁的**设置**直达参数，录音时可从顶部停止。

**语种提示**旁的**选择**可按中文、英文或代码搜索 30 种语言。选择默认项可清除提示。顶栏的语言菜单只切换界面语言。悬停、聚焦或轻触参数旁的 **?** 可查看用途、范围和限制，按 Esc 关闭。

保存密钥、重新打开页面或同步设备密钥时，网页会通过同源的 `GET /v2/policy` 验证。先匿名访问，收到 401 后才用密钥复查。新密钥验证失败时保留原值。允许匿名访问的服务显示**无需密钥**，旧服务缺少该接口时显示**未验证**。可随时在 **API Key** 中手动验证。

如果其他标签页更换或清除了设备密钥，文件页在上传过程中或有未下载的校对稿时会暂停后续上传，暂用原凭据接收已发请求的结果。等上传结束，记下任务号并下载校对稿，再点**同步密钥**。切换后需重新确认剩余文件的提交。

打开**任务队列**（`/web-ui/tasks`）可查当前凭据能访问的共享记录。没有收到任务号时先在这里核对，避免重复提交。已有编号时只需重新查询。离开页面不会取消任务，刷新 `/web-ui?task=任务号` 会重新查询原任务。任务已删除或过期时会提示不存在。需要回听时，可在**导入与新建**中重新关联本地音频。删除归档记录会影响所有有权访问的人。

`/web-ui/speakers` 用于管理声纹。登记或追加样本前，确认本人授权、登记对象和音频留存策略。本稿改名不会修改声纹库。删除声纹不可撤销，详见[声纹管理](api/v2/speakers.md)。

![在分段时间轴上回听随包示例稿，按说话人筛选并查看识别详情](images/offline.webp)

## 手机上的操作

| 导入录音 | 回听和校对 |
| --- | --- |
| ![手机端选择文件、试听或查看示例稿](images/mobile.webp) | ![手机端回听时间轴、说话人标记与详情导出入口](images/mobile-review.webp) |

在文件页点**设置**调整下一次任务。进入稿件后点**筛选**缩小阅读范围，通过**详情与导出**查看原始结果或保存副本。两张图展示的都是[随包合成示例](../asr-service/app/web/assets/example/README.md)，A/B/A 来自参考稿。

## 为什么没有词时间

`with_words` 请求返回每个词的起止时间。它出现在 `result.warnings` 中，表示服务未完全满足这项请求。可在**识别详情**查看覆盖段数，点标签旁的 **?** 查看解释。

先检查[能力查询](api/v2/basics.md#能力查询)中的 `word_timestamps`，实时场景看 `stream.word_timestamps`。再检查本次是否关闭词时间、结果中的 `warnings` 和各段的 `words`。支持对齐的服务也可能有个别句子对齐失败。缺词时间时仍可按句定位和导出字幕。校对过的句子按句定位。

有些词有时间记录，但起止时间相同。校对时仍能看到文字，回听请点所在的句子。

## 实时为什么停顿后才出字

在**会话设置**里按服务能力调整降噪、分段和说话人参数。开始时锁定本场设置，结束后可以调整下一场。文件和实时设置只影响对应请求或会话，网页不能切换服务加载的模型。

`/web-ui/stream` 中，`stream.partial_results=false` 表示整句返回，服务检测到停顿或达到切段条件后才发定稿。支持增量的服务会先发可能变化的临时文字。停止后等待尾句，强制结束可能丢失尾句。导出只包含定稿。

推流时点时间表头切换正序和倒序。点**筛选**可查找文字，按场次选择说话人，或隐藏说话人、事件和场景、词数。关闭事件后，只有场景的空白行也会隐藏。**全部原稿 TXT** 始终按原序导出各场定稿。停止后可在分场校对和识别详情中查看事件标签。点标签右侧的箭头展开分项得分，各类声音可同时出现，分数不必合计为 100%。校对页标签旁的百分比是服务返回的事件置信度。

录音需要 HTTPS 或本机回环地址及麦克风授权。也可用短音频模拟推流，默认在浏览器解码。选择增强解码才从公网 CDN 下载 ffmpeg-wasm，失败后尝试原生解码。长录音建议使用文件页。实时不可用时请管理员检查 `stream.enabled` 和代理的 WebSocket 升级。

![实时文件推流中的定稿、说话人、场景分项得分和词数](images/online.webp)

图中把随包录音重复两遍模拟推流。对照上面的参考稿，服务在这个时点将前两句都标为了 A。短句可能被归为同一人，匿名标签只描述本次会话中的分组，不能作为身份凭据。

## 如何接入

在成功结果中打开接入示例。用 `ASR_URL` 指定服务或代理根地址（不含 `/v2`），`ASR_AUDIO` 指定音频路径，需要鉴权时设置 `ASR_API_KEY`。cURL 示例使用 Bash 和 jq，Python HTTP 示例使用 httpx。历史任务缺少提交参数时只提供通用示例。重新执行会发起新请求。

本页提交的离线任务开启 ITN 后，示例会包含 `with_itn=true`。为保护业务信息，示例省略场景提示和热词。需要复现时，请自行补充 `context` 和每个词对应的 `hotwords` 字段。

- [异步转写](api/v2/transcription.md#提交-asr-任务)用 `POST /v2/asr` 提交一次，按编号[查询任务](api/v2/tasks.md#查询任务详情)直到终态。同步 `POST /v2/asr/sync` 和仅标注 `POST /v2/audio/tag` 直接返回结果，不创建任务。
- [实时转写](api/v2/transcription.md#实时转写)示例使用 Python 3.11+、websockets 16 和 16 kHz 单声道 PCM16 WAV。通过 `/v2/asr/stream` 发送音频，发送 `stop` 后继续读取 `final` 和 `session.closed`。[兼容协议](api/compat.md)以服务的 `compat` 声明为准，路径与返回字段有区别。
- Python HTTP 客户端复用现有服务。[进程内调用](development.md#在-python-中调用离线流程)通过 `open_offline` 在调用方装配语音内核，无需启动 HTTP 或网页。

连接异常时点击当前页顶部的服务状态，选择**重新检查**，或查看本页最近失败并**复制诊断**。先核对同源 `/v2/health`，遇到 401 更新密钥。服务就绪但上游不可用时请管理员检查[远端部署](deployment.md)。独立网页仍可查看帮助、示例和已加载稿件。后端恢复后重新检查即可。

## 部署方式

以下 Bash 命令从仓库根目录执行。前两种是互斥的 CPU 容器示例，首次启动可能下载模型。示例只绑定回环地址，使用独立命名卷。对外部署前请配置 HTTPS 和[服务鉴权](configuration.md#安全)。GPU、vLLM、Windows 和远端网关安装见[部署指南](deployment.md)。

### 仅 API

已有完整服务时，启动加 `--no-web` 即可关闭网页。若要从镜像中移除网页和 Markdown，使用 CPU 镜像的 `api` 目标。

```bash
docker build -f docker/Dockerfile.cpu --target api -t qwen3-asr-api:local .
docker run -d --name qwen-api -p 127.0.0.1:8765:8765 \
  -v qwen-api-models:/app/models -v qwen-api-data:/app/data \
  qwen3-asr-api:local --no-config --no-web --enable-stream --enable-task-store
```

构建时检查 `/app/app/web` 和 Python `markdown` 均不存在。启动就绪后，`GET /` 应返回 JSON，`/web-ui`、网页资源和帮助媒体应为 404。FastAPI 的 `/docs` 独立保留。

```bash
base=http://127.0.0.1:8765
curl -fsS "$base/v2/health"
curl -fsS "$base/"
for path in web-ui web-ui/assets/common.js web-ui/docs-media/offline.webp docs; do
  curl -sS -o /dev/null -w "$path %{http_code}\n" "$base/$path"
done
```

源码部署可在 `asr-service/` 下按环境安装 `requirements-api.txt`、`requirements-api-cpu.txt` 或 `requirements-api-vllm.txt`，使用 `python -m app.main --no-web` 和对应引擎参数启动。

### 一体部署

```bash
docker build -f docker/Dockerfile.cpu -t qwen3-asr:local .
docker run -d --name qwen-bundled -p 127.0.0.1:8765:8765 \
  -v qwen-bundled-models:/app/models -v qwen-bundled-data:/app/data \
  qwen3-asr:local --no-config --web --enable-stream --enable-task-store
```

普通、CPU 和 vLLM 默认镜像都随附网页、Markdown 和公开帮助。普通示例配置 `web: true`，远端示例 `web: false`，命令行优先。`--no-config` 跳过配置文件。待 `curl -fsS http://127.0.0.1:8765/v2/health` 返回 `ready`，打开 `http://127.0.0.1:8765/web-ui`。文件页挂载成功后，根路径返回 307。网页和 API 共用一个服务进程和端口。

### 独立网页

已有 ASR 时无需修改或重启它。网页宿主提供 `/web-ui` 及其子路径。直接请求宿主的 `/` 时，文件页就绪返回 307 跳转到 `/web-ui`，入口资源不全返回 503。以下两种安装任选一种。

```bash
docker build -f docker/Dockerfile.web -t qwen3-asr-web:1.0.0-rc.1 .
docker run -d --name qwen-web -p 127.0.0.1:8767:8766 qwen3-asr-web:1.0.0-rc.1
```

也可用 Python 3.10+ 在独立环境启动，不需要推理依赖、模型、ASR 配置、数据库或 Node.js。

```bash
cd asr-service
venv="$HOME/.venvs/qwen-asr-web"
python3 -m venv "$venv"
"$venv/bin/python" -m pip install -r requirements-web.txt
"$venv/bin/python" -m uvicorn app.web.standalone:create_app --factory --host 127.0.0.1 --port 8767
```

独立镜像把 `app/__init__.py` 和完整的 `app/web/` 放在 `/app` 下。帮助从其上一级读取两个 README、`docs/`、`docs/api/`、`docs/api/v2/`、`docs/api/compat/` 直接包含的 Markdown 及 `docs/images/` 的 WebP 截图与 SVG 架构图。复制部署时保留这个相对布局、随包样例和仓库根目录下 `skills/qwen3-asr-service/` 的指令、脚本和两份使用手册。只访问宿主端口 8767 可看帮助和预览，识别需要下一步代理。

### 同源代理

在与两个服务同机的 Nginx 上，将[代理示例](../docker/web-ui.nginx.conf.example)放进 `http` 块包含的目录。以下假设 Nginx 已运行，且目标文件名未占用。首次重载前分别核对两个上游的宿主端口，最后一条命令用 jq 查看代理实际连接的服务。

- `qwen_web_ui` 指向网页宿主 8767。Docker 示例将它映射到容器内的 8766。
- `qwen_asr` 负责 `/v2/`，默认指向 8765。若目标是仓库的 `docker-compose.vllm.yml`，请将此处改为 `server 127.0.0.1:8766;`，即 Compose 发布的 ASR 宿主端口。

```bash
sudo install -m 0644 docker/web-ui.nginx.conf.example /etc/nginx/conf.d/qwen-web.conf
sudoedit /etc/nginx/conf.d/qwen-web.conf
sudo nginx -t && sudo nginx -s reload
curl -fsS http://127.0.0.1:8080/v2/health | jq '{status, mode}'
```

先确认 `status` 为 `ready` 且 `mode` 与目标一致（`standard`、`remote` 或 `vllm`），再打开 `http://127.0.0.1:8080/web-ui`。若不一致，先纠正 `qwen_asr`，不要填写密钥或上传录音。

代理保留 Bearer 请求头和查询参数。`/v2/asr/stream` 通过 HTTP/1.1 的 `Upgrade`、`Connection` 升级，开始推流时应看到 101。另需旧版或兼容接口时依示例注释放行 `/v1/` 和 `/compat/`。按整个请求体调整上传限制，预留 multipart 开销。

浏览器通过 `token` 查询参数鉴权。上游连接失败时，Nginx 错误日志也可能包含完整请求行。示例只在原生 WebSocket 路径关闭访问日志、丢弃错误日志，普通 HTTP 请求仍可用于排错。其他网关和 ASR 服务需分别配置和核查日志脱敏。

在隔离测试代理上把 `qwen_asr` 临时指向未监听的端口，重载后用下面的占位值模拟故障。两次请求应返回 502。检查本次代理访问日志和错误日志，确认能找到 `/v2/health` 的上游故障，且两份日志均不含 `WS_LOG_PROBE`。恢复测试上游并重载。不要使用真实密钥。

```bash
curl --http1.1 -i -H 'Connection: Upgrade' -H 'Upgrade: websocket' \
  'http://127.0.0.1:8080/v2/asr/stream?token=WS_LOG_PROBE'
curl -i http://127.0.0.1:8080/v2/health
```

## 升级与回退

网页版本 `1.0.0-rc.1` 与服务版本分别管理。HTML 使用 `Cache-Control: no-store`，脚本和样式使用 `/web-ui/assets/v/<16 位资源摘要>/...`。原有不带版本的路径仍可访问。代理应保留响应头，避免缓存 HTML 或改写资源版本。

1. 保留旧镜像、代理配置和旧网页进程。记录 `qwen_web_ui` 的原宿主端口（本例 8767）、ASR 进程号、一个已有任务号和当前资源摘要。用新镜像在另一端口启动网页，例如 `docker run -d --name qwen-web-next -p 127.0.0.1:8768:8766 qwen3-asr-web:1.0.0-rc.1`。检查新端口的文件页、示例和帮助。
2. 只把 `qwen_web_ui` 的端口改为 8768，保持 `qwen_asr` 不变。为旧标签页保留旧摘要的专用路由，见下方示例。执行 `sudo nginx -t && sudo nginx -s reload`。不要重启 ASR 或更换其配置、模型和数据库。
3. 从代理刷新，核对页面资源摘要一致、没有脚本 404、原任务可查、ASR 进程未变。用获准的录音确认新任务和实时尾句。若加载失败，先重试模块，保存校对稿后再强制刷新。仍失败时将 `qwen_web_ui` 恢复为原宿主端口（本例 8767），检查并重载 Nginx。待旧标签页退出再移除对应临时路由和旧进程。

临时路由放在 `server` 中，将摘要和 8767 替换为旧网页实际使用的值。回退时同理保留新摘要到新网页端口（本例 8768）的路由，供仍打开的新版页面取资源。

```nginx
location ^~ /web-ui/assets/v/0123456789abcdef/ {
    proxy_pass http://127.0.0.1:8767;
}
```

**旧版兼容**。新版网页连接 `711fe15` 服务时按旧方式查询历史，文件名只搜索已加载记录，无分页，保留期和声纹策略显示未知。该服务未声明安全操作意图，网页可查询进度，禁用取消与删除。旧网页连接新服务时，未带 `intent` 的 DELETE 仍可能删除仅存于库中的记录。`711fe15` 只有一体网页，回退到它需保留原有一体部署。独立升级应回退到上一个独立网页镜像。

仅 API 或一体部署升级会替换 ASR 进程。先排空任务，停服后备份配置与数据卷，保留模型和旧镜像。切换镜像时沿用相同挂载和启动参数。回退前单独保存升级后的数据，避免用旧快照覆盖新增记录。
