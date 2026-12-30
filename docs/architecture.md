# Qwen3-ASR Service 架构说明

**中文** | [English](architecture_EN.md) · [部署指南](deployment.md) · [API v2](api/v2.md) · [Web UI](webui.md)

一段会议录音从浏览器传进来，服务先接收文件、派发任务，再找出人声、识别文字、整理时间和说话人。最后，网页把返回的分段排在时间轴上。**入口决定调用方怎么等结果，运行模式决定模型在哪里执行，实际加载的组件决定能提供哪些附加信息。**

## 集成入口与模型调用

![同步 HTTP 与 Python 直调、异步队列共用离线推理名额，实时 WebSocket 按连接管理状态](images/architecture.svg)

### 同一份录音的四种调用方式

| 场景 | 调用 | 取结果 | 忙时行为 |
| --- | --- | --- | --- |
| 短录音，调用方可以等 | `POST /v2/asr/sync` | HTTP 200 的响应体直接包含 `full_text`、`segments` | 名额被占用返回 503，等待超时返回 504 |
| 长录音，需进度、取消或刷新重查 | `POST /v2/asr` | 保存 `task_id`，轮询 `GET /v2/tasks/{task_id}`，完成后取 `result` | 进入有容量上限的队列 |
| Python 进程内直接处理 | `service.transcribe(path)` | 返回与同步 HTTP 相同结构的字典 | 抛出 `OfflineBusy` |
| Python 程序要管理任务 | `service.submit(path)` | 用 `service.tasks.wait_done(id, timeout=30)` 等待，超时返回 `None` | 进入该实例的队列 |

[原生 HTTP](api/v2/transcription.md) 和 [Python](development.md#在-python-中调用离线流程) 使用同一套参数校验和装配代码。`open_offline()` 在调用进程内加载引擎，多份文件可以复用一个实例。要访问已运行的服务，请使用 HTTP 客户端。Python 直调无需启动任务线程或打开任务库。

**并发按引擎实例计算。** 同一组引擎只有一个离线执行名额。直接调用立即尝试取得名额，任务工作线程可以等待。取消、超时或断连后，服务请求停止后续工作，当前推理退出后才释放名额。HTTP 上传副本由服务清理。Python 原文件由调用方保管，任务执行结束前须保留。

### 网页和兼容接口走哪条路

- **Web UI** 文件页逐个上传并查询任务，任务队列页按凭据列出可见记录。实时页连接 `/v2/asr/stream`。网页通过公开的 v2 接口访问服务。
- **OpenAI** 文件转写内部提交任务、等待并映射响应。即使使用 SSE，也先等待转写。实时接口将事件映射为增量和完成通知。以 `completed` 对应的最终文本为准。
- **DashScope** 录音文件接口接收 URL，按文件下载并提交子任务，客户端用兼容任务编号查状态和结果地址。实时支持 Paraformer 和 Qwen 两套消息格式。
- **旧客户端** 仍可使用 [v1 任务接口](api/v1.md)。原生同步入口仅在 v2 提供。[兼容接口](api/compat.md) 各有启动开关，任务编号与结果结构按各自协议读取。

## 模型跑在哪里

| 启动模式 | 主识别模型 | 文件处理入口 | 适用场景 |
| --- | --- | --- | --- |
| `standard` + CUDA | 本机 Transformers | `ASRPipeline.run` | 需要本机 GPU、整句实时或词时间 |
| `standard` + CPU | 本机 OpenVINO | `ASRPipeline.run` | 没有 GPU，句级时间够用 |
| `vllm` | 本机 CUDA 上的 vLLM | `run_vllm_offline` | 需要实时句中增量或已有独立的 vLLM 运行环境 |
| `remote` | 单独部署的 HTTP 服务 | `ASRPipeline.run` | 网关负责切片和整理结果，主模型在另一进程或机器 |

启动时按 `--serve-mode` 选择模式。模型、设备和上游地址随进程配置。单次请求可选语种、分段和已加载的辅助能力。更换主模型需重启或切换服务实例。只更新独立网页可以保留原来的模型进程。

![业务端向 CPU 网关提交文件，网关校验上游模型名、提交 WAV 片段并在本地处理返回文本](images/gateway.svg)

**两个网络方向要分清。** `--enable-openai-api` 允许客户端按 OpenAI 格式访问本服务。`--serve-mode remote` 才指定将识别工作交给上游。网关启动时从 `remote_base_url`（通常以 `/v1` 结尾）请求 `GET /models`，核对 `remote_model`。转写时向 `POST /audio/transcriptions` 提交 WAV 片段。只有聊天接口的端点无法完成这两步。

网关仍需 FFmpeg 和本地 FSMN 语音检测模型。对齐、分人、标点等按需加载。`ASR_API_KEY` 用于客户端访问网关，`ASR_REMOTE_API_KEY` 仅供网关调用文件上游。部署前应确认录音允许发送给该上游。详见 [CPU 网关部署](deployment.md#cpu-网关接独立文件转写服务)。

## 处理流程

### 为什么模型分块和字幕分句不同

1. **统一音频格式。** FFmpeg 将输入转换为 16 kHz 单声道音频。standard 和 remote 用 FSMN 找到人声，按上限合并成识别块。本地 vLLM 用 Silero 确认人声。启用说话人分离时，Silero 定位人声区间，能量检测辅助合并短停顿和选择换人切点。
2. **逐块取文字。** 引擎将模型输出整理为 `ASRResult`，包含正文，可带语种、块编号和相对该块起点的词时间。远端引擎负责转换上游返回的文字和时间。
3. **按需补齐。** 保留已有标点，仅在需要时恢复标点。逐块核对词序、正文覆盖和时间边界。remote 可用 `--remote-word-timestamps` 向上游请求词时间，用 `--remote-enable-align` 在网关补齐无效或缺失的块。这两个开关独立。
4. **回到整段录音的时间轴。** 例如一个块从第 38 秒开始，块内第 1.2 秒出现的词在稿件中从第 39.2 秒开始。分句结合标点、停顿、词边界和换人位置。最终一条字幕可能跨块，一个块也可能产生多句。
5. **标注和汇总。** 分离用 CAM++ 声音特征区分匿名说话人。声纹识别还要启用库、鉴权并请求匹配。声音事件与正文可同时存在，单独标注可用 `POST /v2/audio/tag`。最终检查每段实际得到的字段及 `warnings`。

**末词越过片尾时。** 本地对齐器按固定时间格输出。末词起点在片内、终点落在覆盖片尾的第一个刻度时，将终点限制在实际片尾。若终点落在更晚的刻度，可仅给对齐输入补一格静音，重试一次。此前各词及其时间、末词文字和起点必须全部不变，终点还须回到原片尾对应的首个刻度。无法确认时保留正文，受影响的段省略 `words`。

**限长切出零时长片段时。** 如果 `max_segment` 产生的切点把零时长词单独留在一段，服务会尝试在同一子句内把切点提前到最后一个有时长的词之前。只有左右两段都有可用于说话人投票的音频，且调整后时长符合限制，才移动切点。各词时间不变，独立的零时长句仍缺少分人依据。

### 怎样判断返回的信息是否完整

先用 `GET /v2/capabilities` 查看本次启动的能力。顶层字段对应离线，实时查看 `stream`。`features` 中 `native` 表示后端原生能力（`null` 表示未知），`auxiliary` 指明辅助来源，`can_disable` 说明调用方能否关闭。再看单次[结果](api/v2/tasks.md#结果结构)的 `warnings`、`segments[].words` 和 `segments[].speaker`。

例如，上游只返回一段三句对话的文字，客户端同时请求 `with_words=true` 和 `diarize=true`。下表说明网关正常处理时，不同配置会返回哪些内容。

| 网关加载的组件 | 词时间 | 说话人标签 | 缺项提示 |
| --- | --- | --- | --- |
| 两项都关 | 无 | 无 | `with_words`、`diarize` |
| 仅对齐 | 有 | 无 | `diarize` |
| 仅分离 | 无 | 有 | `with_words` |
| 对齐与分离 | 有 | 有 | 无 |

**静音、缺项和失败有不同含义。** 正常无声可成功返回空正文。对齐或分人不完整时，可保留正文并提示缺项。standard 部分块识别失败时，原生结果保留成功段、失败时间范围和 `asr` 提示，OpenAI 文件转写会报错。所有块失败时原生同步返回 500，远端主转写失败返回 502，排队任务进入 `failed`。

### 实时转写何时出字

![同一段话的事件顺序。整句模式等到句末发送 final，增量模式先发送可修订的 partial](images/stream.svg)

图中只示意事件顺序。客户端收到 `session.created` 后发 `start` 和音频帧。用同一句的 `partial` 更新临时文本，收到 `final` 再保留定稿。发出 `stop` 后继续读取尾句，直到收到 `session.closed`。录音文件里的时间以秒计，原生实时消息里的句子起止时间以毫秒计。

| `stream.backend` | 输出 | 能力边界 |
| --- | --- | --- |
| `vad-offline` | 分段后返回 `final` | standard 可按装配返回词时间和说话人。remote 整句复用文件上游，实时无这两项 |
| `vllm-native` | `partial`、`final` | 本地 vLLM 增量解码，实时无词时间和说话人 |
| `remote-qwen-streaming` | `partial`、`final` | 另配 `--remote-stream-url`，每个上游 demo 限一个会话，自动检测语种，实时无词时间和说话人 |

实时会话不进入文件队列，仍可能与离线任务共用模型和设备。检查 `stream.enabled`、`stream.partial_results` 和连接返回的能力。未生效的参数可能触发 `params_ignored`。详见 [实时协议](api/v2/transcription.md#实时转写) 与 [分模式能力表](api/v2/basics.md#按模式选择能力)。

## 项目结构

从仓库的 [asr-service/app](../asr-service/app) 读起。目录是代码职责的划分，可以在同一进程运行。

| 想查的问题 | 从哪里读起 | 追踪重点 |
| --- | --- | --- |
| 配置为什么没生效 | [main.py](../asr-service/app/main.py)、[utils](../asr-service/app/utils) | `arg_schema.py` 定义选项，`config_file.py` 合并配置，`validation.py` 校验单次请求 |
| HTTP 与 Python 如何共用模型 | [offline.py](../asr-service/app/offline.py)、[runtime/assembly.py](../asr-service/app/runtime/assembly.py) | 启动装配、上下文退出和资源回收 |
| 入口返回什么格式 | [api](../asr-service/app/api) | `routes.py`、`ws_routes.py`、`common_routes.py` 及 `compat/` 中的协议适配 |
| 任务为何等待、取消或过期 | [runtime](../asr-service/app/runtime) | `offline.py` 管理名额，`task_manager.py` 管队列，`task_store.py` 管 SQLite |
| 文字、时间和说话人怎样合并 | [pipeline](../asr-service/app/pipeline)、[engines](../asr-service/app/engines) | `asr_pipeline.py`、`sentence_segmenter.py`、`offline_auxiliary.py` 和 `asr_result.py`，vLLM 另看 `runtime/vllm_offline.py` |
| 句中结果从哪里来 | [实时会话](../asr-service/app/runtime) | `stream_session.py`、`vllm_stream_session.py`、`remote_stream_session.py` |
| 网页如何单独运行 | [web](../asr-service/app/web) | `mount.py` 挂载路由，`standalone.py` 启动独立宿主，`assets/` 按页面和功能加载模块，首次访问帮助时加载 Markdown |

## 关键设计

- **三种网页部署。** 一体部署在同一端口提供网页和 API。`--no-web` 关闭网页，CPU 镜像的 `--target api` 还会去掉网页和文档。独立部署由同源代理把 `/web-ui` 送到网页宿主、`/v2/` 送到 ASR，实时路径需转发 WebSocket 升级。见[部署与回退](webui.md#部署方式)。
- **任务与本地校对分开保存。** 启用任务持久化后，`data/tasks.db` 可保留任务结果，重启时未完成的任务标记为失败。`/web-ui?task=任务号` 重新读取服务器记录。回放音频和浏览器内的未下载编辑不会随任务号恢复。
- **模型和身份数据分开管理。** `models/` 存放权重，`data/speakers.db` 存放声纹登记信息。换镜像前备份配置和数据，保护好声纹库与可选的登记音频。`GET /v2/policy` 提供当前留存和登记策略。
- **接入示例。** [Python 离线调用](../asr-service/examples/offline.py)适合在进程内复用模型。[网关客户端](../asr-service/examples/gateway.py)演示如何调用已经运行的服务。
