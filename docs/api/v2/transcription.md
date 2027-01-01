# 转写（v2）

[← API v2 概览](../v2.md) ｜ **中文** | [English](transcription_EN.md)

离线短音频可同步取得结果，长音频建议提交任务，便于查询进度和取消。调用方选择入口，服务不会根据音频长度切换。实时转写使用 WebSocket，逐句返回。

## CPU 网关调用示例

按[部署说明](../../deployment.md)启动 remote 网关，从仓库根目录运行。客户端用 Python 3.11+、httpx 和 websockets 15 或 16。鉴权时只给客户端设置 `ASR_API_KEY`。默认请求 `http://127.0.0.1:8765`，可加 `--url` 和 `--language en`。

```bash
python asr-service/examples/gateway.py sync short.wav
python asr-service/examples/gateway.py task long.wav
python asr-service/examples/gateway.py sentence short.wav
```

同步示例直接打印结果，任务示例等待结束后打印结果。整句示例需要 16 kHz 单声道 PCM16 WAV，按实时速度发送，结尾发 `stop` 并等待 `session.closed`。每句只返回 `final`。增量需要独立的 streaming 服务和 `remote_stream_url`，每实例限一个会话。远端实时不提供词时间和说话人，原生显式请求会收到 `params_ignored`。离线按返回的 `warnings` 核对降级。

## 目录

- [同步转写 `POST /v2/asr/sync`](#同步转写)
- [提交 ASR 任务 `POST /v2/asr`](#提交-asr-任务)
  - [离线转写增强（实验性）](#离线转写增强实验性)
  - [中文 ITN 的改写范围](#中文-itn-的改写范围)
  - [语言代码取值与归一化](#语言代码取值与归一化)
- [音频标注 `POST /v2/audio/tag`](#音频标注)
- [实时转写 `WS /v2/asr/stream`](#实时转写)
  - [鉴权](#鉴权)
  - [消息流程](#消息流程)
  - [客户端 → 服务端](#客户端--服务端)
  - [服务端 → 客户端](#服务端--客户端)
  - [错误码](#错误码)
  - [WebSocket 关闭码](#websocket-关闭码)

---

## 同步转写

`POST /v2/asr/sync` 仅在 v2 提供，与[提交任务](#提交-asr-任务)共用 multipart 表单、鉴权、文件限制和选项校验。启用鉴权时，以下请求均需加 `-H "Authorization: Bearer $ASR_API_KEY"`。

```bash
curl http://127.0.0.1:8765/v2/asr/sync \
  -F "file=@short.wav" -F "language=zh" -F "with_words=true"
```

HTTP 200 响应体就是[任务详情中的 `result`](tasks.md#结果结构)，直接读取 `full_text`、`segments` 和可选的 `warnings`。请求不入队，不返回 `task_id`，成功或失败都不产生任务历史。

| 状态码 | 处理方式 |
|---|---|
| 400 / 401 / 413 | 分别检查音频格式、时长及选项，鉴权凭据或上传大小。 |
| 422 | 检查是否上传了文件，以及表单字段的类型是否正确。 |
| 500 | 本地转写失败，检查服务日志。 |
| 502 | 远端 ASR 请求失败或响应无效，检查上游服务。 |
| 503 | 服务未就绪或离线推理名额已占用，稍后重试或主动提交任务。 |
| 504 | 上传完成后等待推理结果超时，默认 300 秒，可用 `--sync-timeout` 或 YAML `sync_timeout` 调整。 |

超时或断连后，服务请求停止后续处理并丢弃迟到的结果。正在执行的推理退出后，名额才会释放。OpenAI 兼容接口 `/compat/openai/v1/audio/transcriptions` 仍会提交任务并等待，使用独立的 `--openai-sync-timeout` 和 OpenAI 响应格式。需要 `diarize`、`scene_preset` 等原生选项时请使用 v2。

## 提交 ASR 任务

```
POST /v2/asr
Content-Type: multipart/form-data
```

```bash
curl -X POST http://127.0.0.1:8765/v2/asr \
  -F "file=@/path/to/audio.mp3" \
  -F "language=zh"
```

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| file | 文件 | 必填 | 音频文件，支持 WAV/MP3/FLAC/M4A/AAC/OGG/WMA/AMR/OPUS |
| language | string | null | 识别语言提示，`null`/省略=自动检测；取值与归一化规则见[下方说明](#语言代码取值与归一化) |
| context | string | 无 | 实验性场景提示，最多 512 个字符 |
| hotwords | 重复的 string 字段 | 无 | 实验性热词，每个字段一个词。去重后最多 64 个词，每词最多 64 个字符 |
| with_itn | bool | false | 实验性中文逆文本规范化（ITN），需明确指定中文，如 `language=zh` |
| identify_speakers | bool | false | 对分离出的说话人做声纹识别（需说话人分离与[声纹库](speakers.md#说话人分离与声纹识别)均已启用） |
| return_speaker_id | bool | false | 命中/登记的说话人在 `segments[].speaker_id` 回传声纹库 uuid（供客户端记忆声纹；`result.speakers[]` 映射恒含 `speaker_id`，本开关仅控制是否落到段级） |
| with_punc | bool | 服务端默认 | 仅给缺少句末标点的块补齐。关闭时跳过恢复，保留识别文本中已有的标点 |
| with_words | bool | 服务端默认 | 使用有效的原生词时间，缺失时尝试已加载的对齐器。关闭后不请求词时间、不对齐 |
| diarize | bool | 服务端默认 | 是否做说话人分离（关闭可省算力；需说话人引擎已加载） |
| max_segment | int | 服务端默认 | VAD 切片合并时长上限（秒），范围 `[1, 30]`。显式设置时还用于分句，有词时间的长句按词边界切分，单个超长词保留完整时间 |
| speaker_id_threshold | float | 服务端默认 | 声纹 1:N 识别阈，范围 `[0, 1]`，需启用声纹识别并传 `identify_speakers=true` |
| speaker_id_margin | float | 服务端默认 | 声纹 top1-top2 margin，范围 `[0, 1]`，生效条件同上 |
| scene_preset | string | 服务端默认 | 场景预设 `balanced`、`live` 或 `music`，未知名称回退到 `balanced`。需启用音频标注和场景识别 |

省略 `with_punc`、`with_words` 或 `diarize` 时沿用服务端默认值。显式传 `true` 或 `false` 请求开启或关闭。声纹识别依赖说话人分离，`return_speaker_id` 和两个声纹阈值依赖 `identify_speakers=true`。数值越界返回 400。未生效的选项见同步响应的 `warnings` 或任务的 `result.warnings`。

#### 离线转写增强（实验性）

先通过 [`GET /v2/capabilities`](basics.md#按模式选择能力) 查看当前服务支持的选项。三项可独立使用，缺项视为不可用。原生 v2 同步、异步和 v1 异步共用表单。[Python 示例](../../development.md#python-离线转写增强)使用同名参数，`hotwords` 传字符串列表。

下面的同步请求适用于已启用 ITN 的 Qwen Transformers 或 vLLM 离线服务。每个热词单独传一次 `hotwords`。只需要辅助识别时，省略 `with_itn` 即可，无需安装 ITN。

```bash
curl http://127.0.0.1:8765/v2/asr/sync -F "file=@call.wav" -F "language=zh" \
  -F "context=这是一段电力调度通话。" -F "hotwords=芦汀线" -F "hotwords=差动保护" -F "with_itn=true"
```

建议先试一句场景提示，必要时再加少量相关专名。standard 的 Qwen Transformers 后端和 vLLM 离线模式都将场景和热词合成一个模型提示。热词去首尾空白、去空项、按顺序去重，保留词内逗号，以空格相连。场景与词表间换行，含分隔符共限 1024 个字符。OpenVINO 和 remote 不使用提示，remote 不向上游转发业务词。

两种离线模式都会检查提示复述。命中后只撤去该块的提示重试一次，其余块继续使用原提示。

- **场景和组合提示**分别计算长度。场景描述满 8 个字符才检查整段场景复述。场景和热词同时提供时，两者合计满 8 个字符才检查完整组合提示。计数时分别去掉空白和末尾的句号、问号、感叹号。
- **热词表**有两个或更多词时，服务会单独检查整份词表的复述，不受 8 字限制。对短音频，还会检查按原顺序连续输出大半份热词表的情况。

**短口令建议只提示容易听错的术语。** 例如识别「差动保护动作」时，可先只传 `hotwords=差动保护`。把整句拆成「差动保护」「动作」两个热词容易触发重试，撤掉提示后可能出现同音错字。

当两个或三个热词组成一句口令时，如果两次识别的正文一致，且无提示重试得到连写的短句，服务保留重试结果及其词时间。达到上述长度的完整场景或组合提示、空格分隔的完整多词清单仍按复述处理。重试仍复述、没有正文或失败时，该块标为 `[识别失败]`，其他成功块保留。所有有声块均失败时，整次转写失败。

#### 中文 ITN 的改写范围

[启用 ITN](../../deployment.md#选装中文-itn实验性) 后，以下请求也适用于 OpenVINO 和 remote 网关。请用自己的中文录音替换 `call.wav`。即使自动检测到中文，也需要在请求中明确指定中文。

```bash
curl http://127.0.0.1:8765/v2/asr/sync \
  -F "file=@call.wav" -F "language=zh" -F "with_itn=true"
```

同步响应节选如下。异步任务请从[任务详情](tasks.md#结果结构)的 `result` 读取相同字段。

```json
{
  "full_text": "今天增长了百分之十二点五。",
  "segments": [
    {
      "text": "今天增长了百分之十二点五。",
      "display_text": "今天增长了12.5%。"
    }
  ]
}
```

**`full_text` 和 `segments[].text` 始终保留原稿。** 只有改写段才有 `display_text`，其余段读取 `text`。词时间仍对应原稿。当前规则只转换能确认读法和边界的片段。

| 类型 | 匹配条件 | 原稿 | 阅读稿 |
| --- | --- | --- | --- |
| 日期 | 完整有效的年月日 | 二零二六年十二月三十一日。 | 2026/12/31。 |
| 百分比 | 「百分之」后接明确数值 | 百分之十二点五。 | 12.5%。 |
| 验证码 | 4 或 6 位，保留前导零 | 验证码是零一二三。 | 验证码是0123。 |
| 订单号 | 8 位，保留前导零 | 订单号是零一二三四五六七。 | 订单号是01234567。 |
| 按人计价 | 「每人」后接 10 至 999 的完整整数读法，单位为「元」或「块钱」 | 每人一百五十元。 | 每人150元。 |

编号要求「验证码」「订单号」或「订单编号」后紧跟「是」「为」或中文冒号，再逐位读出中文数字。「每人一百五元」读法含糊，「共一百五十元」缺少「每人」，都保留原文。疑似跨段续读时不拼接，例如「百分之九十」后接「五请记录」时，前段保留原文。

`warnings` 会列出不支持或因复述重试而撤去的选项。请求 ITN 且有正文时，未明确指定中文、ITN 未就绪或处理出错会提示 `with_itn`。静音或规则未命中本身不会触发提示。实时 WebSocket、OpenAI 和 DashScope 兼容接口不提供这三项增强。

#### 逐块补齐与降级

四个[离线入口](../../development.md#在-python-中调用离线流程)共用以下规则。

1. 先判断句末标点。`到了！`、`“Wait.”` 都会保留，`3.14` 中的点不算句末。只有缺标点的有声块才调用已加载的恢复模型。关闭恢复时，若后端无法关闭原生标点，保留原文并提示 `with_punc`。
2. 在标点确定后，按块核对词序、正文覆盖、时间单调性和边界。合法词时间无需语种即可采用。需对齐的块依次采用有效的上游 `language`、Qwen 文本前缀、请求语种。语种未知或对齐器不支持时跳过补齐。分句后再检查一次，其他块的有效词时间保留。
3. 标点、对齐或说话人步骤最终失败时，正文仍可用。读取去重的 `warnings`，再按段检查 `words` 和 `speaker`。正常静音、未请求的关闭项和成功补齐不产生相应提示。远端主转写失败时，原生同步 HTTP 返回 502，队列任务进入 `failed`。

离线结果中的一个词可以包含标点或数学符号，例如 `1,500`、`src/main.py` 和 `mode=fast`。对齐器省略词内分隔符时，服务按正文顺序还原原文，保留词时间。匹配不会跳过字母、数字或空白来拼接不同的词。详见[词时间和分段边界](../../architecture.md#为什么模型分块和字幕分句不同)。

例如纯文本上游没有语言信息，且本地已开启 `--remote-enable-align` 时，可在上面的请求中加 `language=en`。省略语言且没有原生词时间时，请求 `with_words=true` 只返回正文和 `with_words` 提示。详见[能力矩阵](basics.md#按模式选择能力)。

#### 语言代码取值与归一化

`language` 接受三种写法，服务端在送入引擎前统一归一为引擎语种名：

- **语言代码**：`zh` / `en` / `yue` / `ja` …
- **规范英文名**（大小写不敏感）：`Chinese` / `English` / …
- **带地区子标签**：`zh-CN` / `en_US`（按主标签解析）

远端离线和整句实时使用的 multipart 接口无法传递 `yue` 或 `Cantonese` 提示。服务改用自动检测，离线结果在 `warnings` 中列出 `language`，只保留上游实际识别出的语种。实时会话通过非致命的 `params_ignored` 提示。远端增量始终自动检测。

`zh`、`Zh`、`zh-CN` 和 `Chinese` 均归一为 `Chinese`。无法识别的取值按未指定语种处理，自动检测取决于后端。原生离线表单与 [Python 调用](../../development.md#在-python-中调用离线流程)使用同一规则。

支持语种（30）：`Chinese`、`English`、`Cantonese`、`Arabic`、`German`、`French`、`Spanish`、`Portuguese`、`Indonesian`、`Italian`、`Korean`、`Russian`、`Thai`、`Vietnamese`、`Japanese`、`Turkish`、`Hindi`、`Malay`、`Dutch`、`Swedish`、`Danish`、`Finnish`、`Polish`、`Czech`、`Filipino`、`Persian`、`Greek`、`Romanian`、`Hungarian`、`Macedonian`。

异步提交响应：

```json
{"task_id": "550e8400-e29b-41d4-a716-446655440000"}
```

提交成功仅返回 `task_id`，**识别结果通过任务管理接口轮询获取**——查询详情、结果结构（`segments` / `words` / 说话人增量字段）见[任务管理 · 查询任务详情](tasks.md#查询任务详情)。

**限制**：文件最大 1GB，音频时长 1s ~ 4 小时。

| 状态码 | 含义 |
|--------|------|
| 200 | 提交成功，返回 `task_id` |
| 400 | 不支持的音频格式或选项超出范围 |
| 401 | 认证失败 |
| 413 | 文件超过 1 GiB 上传上限 |
| 503 | 服务未就绪 / 任务队列已满 |

## 音频标注

```
POST /v2/audio/tag
Content-Type: multipart/form-data
```

**前置条件**：服务端启用音频标注（`--enable-audio-tagging`）。未启用时返回 `503`；可先 [`GET /v2/capabilities`](basics.md#能力查询) 预检 `audio_tagging`。

仅做音频事件标注与场景识别，**不做转写**，同步返回结果（非任务异步）。

整份录音的 PCM 数据全为零时，`audio_events` 为空数组。开启 `with_scene=true` 后，场景时间线以 `silence` 覆盖整份录音。非零的微弱信号仍交给模型判断。事件和场景时间均以毫秒为单位。

```bash
curl -X POST http://127.0.0.1:8765/v2/audio/tag \
  -F "file=@/path/to/audio.mp3"
```

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| file | 文件 | 必填 | 音频文件，格式同 `/v2/asr`（WAV/MP3/FLAC/M4A/AAC/OGG/WMA/AMR/OPUS） |
| with_scene | bool | true | 是否输出场景时间线 `scene_timeline`；`false` 时该字段省略 / 为 `null` |
| scene_preset | string | （服务端默认） | 按请求覆盖场景判定预设：`balanced` / `live` / `music` |

> 配置了 API 密钥时同其他接口要求携带 Bearer Token（未配置密钥时免认证）。
>
> 注：本端点无转写文本，**文本感知歌声修正不生效**（详见[配置文档·音频标注](../../configuration.md#音频标注通用音频事件标注--派生场景)）；带伴奏歌声可能判为 `music`，逐句更准的场景请走 `/v2/asr`。

响应：

```json
{
  "audio_events": [{"label": "Speech", "start_ms": 0, "end_ms": 2000, "confidence": 0.9}],
  "scene_timeline": [{"label": "speech", "start_ms": 0, "end_ms": 2000,
                      "scene_scores": {"speech": 0.62, "music": 0.18, "singing": 0.03}}]
}
```

| 字段 | 说明 |
|------|------|
| `audio_events[]` | 按起止时间聚合的事件段：`label`（AudioSet 类别）、`start_ms` / `end_ms`（毫秒）、`confidence`（段内最大概率） |
| `scene_timeline[]` | 连续场景段的游程合并列表：`label`（`silence`/`speech`/`singing`/`music`/`other` 或自定义桶）、`start_ms` / `end_ms`、`scene_scores`（该段各桶概率分布）；`with_scene=false` 时省略 / 为 `null` |

| 状态码 | 含义 |
|--------|------|
| 200 | 标注成功 |
| 400 | 不支持的音频格式 |
| 401 | 认证失败 |
| 413 | 文件超过 1 GiB 上传上限 |
| 503 | 服务未就绪 / 未启用音频标注 |

## 实时转写

```
WS /v2/asr/stream
```

**前置条件**：vLLM 模式默认挂载；standard 和 remote 模式需启用实时（`--enable-stream` 或配置 `enable_stream: true`）。未启用时端点不存在；可先 [`GET /v2/capabilities`](basics.md#能力查询) 预检 `stream.enabled`。

> 浏览器测试页：启动加 `--web` 后访问 `/web-ui/stream`（支持麦克风与音频文件模拟推流）。

### 鉴权

配置了 API 密钥时，连接需携带其一（失败以关闭码 `1008` 拒绝）：

- Query 参数：`ws://host:port/v2/asr/stream?token=sk-your-key`
- 请求头：`Authorization: Bearer sk-your-key`（浏览器 WebSocket API 不支持自定义头，建议用 query）

### 消息流程

```
客户端                                服务端
  │ ──── WebSocket 连接 ────────────────▶ │
  │ ◀─── {"type":"session.created",...} ─ │   连接即声明协议/后端/能力
  │ ──── {"type":"start",...} ──────────▶ │   会话配置
  │ ──── 二进制音频帧 × N ───────────────▶ │   PCM16 小端、单声道
  │ ◀─── {"type":"final",...}（逐句） ──── │   VAD 断句后逐段返回
  │ ──── {"type":"stop"} ───────────────▶ │   结束推流
  │ ◀─── {"type":"final",...}（末句冲刷）─ │
  │ ◀─── {"type":"session.closed",...} ── │
  │ ◀──── WebSocket 正常关闭 ──────────── │
```

### 客户端 → 服务端

**`start`（首条消息，JSON 文本帧）**：

```json
{"type": "start", "audio_fs": 16000, "language": null, "wav_name": "stream"}
```

| 字段 | 默认值 | 说明 |
|------|--------|------|
| audio_fs | 16000 | 音频采样率，允许 8000–96000，非 16k 时服务端自动重采样 |
| language | null | 识别语言提示，`null`/省略=自动检测；取值与归一化规则同[离线提交](#语言代码取值与归一化)（非法/未识别码降级为自动检测，不报错） |
| wav_name | "stream" | 会话名（展示用） |
| identify_speakers | false | 对说话人标签做声纹识别（需 `session.created.capabilities.speaker_identification=true`）。本项和 `return_speaker_id` 只接受 JSON 布尔值，字符串、数字及 `null` 会触发 `invalid_config` |
| return_speaker_id | false | 命中/登记的说话人在 `final.speaker_id` 回传声纹库 uuid（供客户端记忆声纹）；需同时 `identify_speakers=true` 生效，否则被忽略 |
| noise_filter | 服务端默认 | 需 `capabilities.noise_filter_tunable=true`。省略沿用服务端配置，`true` 开启段级过滤，`false` 显式关闭。过滤关闭时，能量和信噪比参数会列入 `params_ignored` |
| energy_floor_dbfs | 服务端默认 | 本会话覆盖绝对能量门（dBFS），范围 `[-90, 0]`，越界回 `invalid_config` |
| snr_min_db | 服务端默认 | 本会话覆盖自适应信噪比门（dB），范围 `[0, 40]`，`0`=关闭该门 |
| speaker_threshold | 服务端默认 | 在线归簇余弦阈值，范围 `[0.2, 0.9]`。未启用说话人分离时，本项及下方两项归簇参数会列入 `params_ignored` |
| speaker_min_seg_ms | 服务端默认 | 短段门槛（毫秒），范围 `[0, 10000]`。短于门槛的语音只匹配已有说话人，未匹配时省略标签，不报处理失败 |
| speaker_max | 服务端默认 | 说话人数上限，范围 `[1, 50]` |
| speaker_id_threshold | 服务端默认 | 声纹识别阈，范围 `[0, 1]`，需支持声纹识别、开启说话人分离并传 `identify_speakers=true` |
| speaker_id_margin | 服务端默认 | 声纹 top1-top2 margin，范围 `[0, 1]`，生效条件同上。未生效的参数会列在 `params_ignored` 中 |
| max_end_silence_ms | 服务端默认 | 断句尾静音，200–2000 毫秒。`stream.endpoint_tunable=true` 时可调。原生增量后端忽略此覆盖项。 |
| max_segment_sec | 服务端默认 | 长句兜底切分（秒），范围 `[1, 60]` |
| chunk_size_sec | 引擎默认 | 实时解码块长，0.5 至 5 秒，含两端。接受数字和数值字符串（如 `"1.0"`），拒绝布尔值。仅本地 vLLM 的 `stream.chunk_size_tunable=true`，不影响客户端音频分包大小。 |
| scene_preset | 服务端默认 | `stream.scene_preset_tunable=true` 时可选择 `balanced`、`live` 或 `music`，仅本次会话生效。未知名称回退到 `balanced`。 |
| with_punc / with_words / diarize | 服务端默认 | 按 `stream.features` 选择。整句模式可跳过本地标点恢复。仅 standard 可按会话启用已装配的词时间和说话人 |

> **参数校验与提示** 以上覆盖仅影响本会话。请先检查 `session.created.capabilities`。当前后端不支持的解码块长或场景预设会触发非致命的 `params_ignored`，支持的参数越界或类型错误会触发致命的 `invalid_config`。
> 参数合法但对应功能未启用（如 `diarize:true` 但服务端未加载说话人引擎）→ 不报错，
> 服务端在 `start` 后补发一条非致命 `error`（`code="params_ignored"`, `fatal=false`），`message` 列出被忽略项。
> VAD 灵敏度 `vad_speech_noise_thres` 受 FunASR 限制为服务端全局配置，不支持按会话调整。

**音频帧（二进制帧）**：PCM16 小端、单声道、采样率与 `audio_fs` 一致。单帧上限 2MB（超限拒帧不断连）。

**`stop`（JSON 文本帧）**：`{"type": "stop"}` —— 冲刷末句后服务端回 `session.closed` 并正常关闭。

**`enroll`（JSON 文本帧，可选）**：会话进行中把某说话人簇显式登记入声纹库，让客户端拿到稳定 uuid。

```json
{"type": "enroll", "label": "B", "name": "张三", "consent": true}
```

| 字段 | 说明 |
|------|------|
| label | 会话内匿名标签（`final.speaker` 的 A/B/C…），最长 32 字符 |
| name | 登记显示名，最长 128 字符 |
| consent | 必须为 `true`（声纹属生物识别信息）；否则回 `enroll_failed` |

> 需 `capabilities.speaker_identification=true` 且本会话已开启说话人分离。服务端取该 label 的当前会话质心作单模板登记，成功回 `enroll.ack`（含 `speaker_id`）。未开启 `identify_speakers` 时，登记查重使用服务端默认阈值和余量。后续 `final` 中的姓名及 ID 仍受识别和 ID 回传开关控制。
> 质量门槛：该 label 已累计的有效语音须 ≥ `speaker_enroll_min_sec`（默认 3s，与离线手动登记一致），不足则回 `enroll_failed`，请让该说话人多说几句后再试。
> 查重：若该 label 的质心已匹配库中既有说话人，则**追加模板复用其 `speaker_id`**（不重复建档；既有为占位名「说话人_NN」时自动改为本次 `name`），`enroll.ack.matched_existing=true`。
> 登记失败一律回非致命 `error`（`code="enroll_failed"`，不断连）。也可由服务端开启 `stream_speaker_auto_enroll` 对未命中簇自动登记（默认关）。

### 服务端 → 客户端

服务端下发的消息均为统一信封，均带 `type`：

| type | 字段 | 说明 |
|------|------|------|
| `session.created` | `protocol`("qwen3-asr-stream") / `protocol_version`("1.0") / `mode` / `backend` / `sample_rate` / `capabilities` / `limits` | 连接建立即下发；`capabilities` 含 `features` / `partial_results` / `word_timestamps` / `languages_auto` / `language_hint` / `speaker_labels` / `speaker_identification` / `scene`（实时场景通知是否下发），以及可调声明 `noise_filter_tunable` / `speaker_tunable` / `endpoint_tunable` / `chunk_size_tunable` / `scene_preset_tunable` / `output_toggles`（标示对应覆盖项本会话是否可调）；`limits` 含 `max_frame_bytes` / `max_backlog_bytes`，超实时推流的客户端应据此控速（参考 `final.end` 反馈的处理进度，保持未处理积压低于上限） |
| `partial` | `seg_id` / `text` | 中间结果（仅 `partial_results=true` 的后端，vad-offline 不产生） |
| `final` | `seg_id` / `text` / `start` / `end` / `words` / `speaker` / `speaker_name` / `speaker_id` / `scene` / `scene_scores` | 句级定稿结果；`start`/`end` 为毫秒；`words` 仅 `word_timestamps=true` 时存在；`speaker`（匿名标签 A/B/C…）仅 `speaker_labels=true` 且本段可判定时存在；`speaker_name` 仅 `identify_speakers=true` 且声纹命中时存在；`speaker_id`（声纹库 uuid）仅 `return_speaker_id=true` 且命中/已登记时存在；`scene`（该段主场景）/`scene_scores`（各桶概率分布）仅 `capabilities.stream.scene=true` 时存在，语义同离线 `segments[].scene` / `scene_scores` |
| `enroll.ack` | `label` / `speaker_id` / `name` / `matched_existing` | 显式 `enroll` 成功回执：`speaker_id` 为该说话人 uuid，`name` 为最终显示名；`matched_existing=true` 表示命中既有说话人并追加模板（未新建） |
| `scene` | `label` / `confidence` / `since` / `scores` | 场景状态切换通知（仅 `capabilities.stream.scene=true` 时下发）：`label` 当前场景；`since` 该场景状态的起始时间戳（毫秒）；`scores` 各内容桶的代表性得分。仅在状态**发生变化**时推送（带迟滞平滑，连续状态只发一次）；逐句场景见 `final.scene` |
| `error` | `code` / `message` / `seg_id` / `fatal` | `fatal=true` 后会话终止 |
| `session.closed` | `reason` | 会话结束 |

vLLM 现在按累计采样点换算毫秒。连续 10 个 100.5 毫秒的包结束于 1005 毫秒，旧版逐包舍尾时为 1000 毫秒。字段类型和单位保持不变。

远端增量后端 `remote-qwen-streaming` 在包内按最长 20 毫秒的窗口检测停顿，同一包可以结束上一句并开始下一句。网关用已加载的 FSMN 确认人声，确认前暂存最近半秒音频，确认后保留检测起点前最多 200 毫秒的轻音。只降低检测输入中过高的音量，发送给上游的音频保持原音量。

未确认人声的片段不会创建上游会话、占用句子编号或产生 `partial`、`final`。检测时间计入会话时钟，首条增量可能略晚。极短或受噪声掩盖的语音可能漏检。

`final` 示例：

```json
{"type": "final", "seg_id": 0, "text": "甚至出现交易几乎停滞的情况。", "start": 320, "end": 3520}
```

`scene` 示例：

```json
{"type": "scene", "label": "speech", "confidence": 0.86, "since": 1000, "scores": {"speech": 0.86, "singing": 0.0, "music": 0.04}}
```

### 错误码

统一信封 `error` 的 `code` 取值：

| code | fatal | 说明 |
|------|-------|------|
| `params_ignored` | 否 | 选项无法生效。通常在 `start` 后发送，远端原生标点也可能在收到该句结果后才能确认 |
| `auxiliary_failed` | 否 | 辅助步骤失败。`message` 列出受影响项，句级提示以 `seg_id` 对应紧随的唯一 `final`。无需重发音频 |
| `invalid_config` | 是 | `start` 消息校验失败（如 `audio_fs` 越界） |
| `frame_too_large` | 否 | 单帧超过 2MB，该帧被丢弃 |
| `backlog_overflow` | 是 | 处理积压超过 8MB（约 4 分钟音频），会话断开 |
| `feed_failed` | 否 | 某段音频处理失败，跳过该段继续 |
| `enroll_failed` | 否 | `enroll` 消息登记失败（格式不合法 / 缺 consent / 未知 label / 样本时长不足 / 功能未启用 / 库故障），不断连 |
| `session_timeout` | 是 | 会话超过最长时长（默认 1 小时） |
| `internal` | 是 | 包括主转写失败。该段没有成功的 `final` |

例如某句的词时间无法补齐时，继续接收正文。`final.start/end` 为毫秒，`final.words[].start/end` 为相对会话起点的秒数。

```json
{"type":"error","code":"auxiliary_failed","message":"辅助处理未完成: with_words","seg_id":0,"fatal":false}
```

### WebSocket 关闭码

| 关闭码 | 说明 |
|--------|------|
| 1000 | 正常结束（stop 流程完成） |
| 1008 | 鉴权失败 |
| 1011 | 服务未就绪 / 致命内部错误 |
| 1013 | 并发会话数超限（默认 16，可调 `max_stream_sessions`） |
