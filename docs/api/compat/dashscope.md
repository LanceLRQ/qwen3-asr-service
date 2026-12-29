# DashScope 兼容接口

[← 兼容接口概览](../compat.md) ｜ **中文** | [English](dashscope_EN.md)

Paraformer 提供异步文件识别和 `WS /inference`，Qwen 实时转写使用 `WS /realtime`。启动时开启 `--enable-dashscope-api`，standard 模式使用 WebSocket 还需 `--enable-stream`。参见[认证与客户端地址](../compat.md#2-认证)。

离线识别设置 `dashscope.base_http_api_url = "http://<host>:8765/compat/dashscope/api/v1"`，通过 `file_urls` 提交文件地址。如需直接上传文件，请用 [OpenAI](openai.md#转写) 或[原生 v2](../v2/transcription.md#提交-asr-任务)。

## 目录

- [提交（异步）](#提交异步)
- [轮询](#轮询)
- [二跳转写结果](#二跳转写结果)
- [实时识别 `WS /inference`](#实时识别)
- [Qwen `WS /realtime`](#qwen-realtime)
- [错误码](#错误码)

---

## 提交（异步）

`POST /services/audio/asr/transcription`，头 `X-DashScope-Async: enable`（必填，缺失 → 400）。

```json
{ "model":"paraformer-v2",
  "input":{"file_urls":["https://example.com/a.wav"]},
  "parameters":{"language_hints":["zh"],"diarization_enabled":false} }
```

| 参数 | 支持 | 映射 |
|------|------|------|
| `input.file_urls[]` | ✅ | 服务端下载（SSRF 防护）；每 URL 一个子任务；单请求 ≤16 个 |
| `parameters.language_hints[0]` | ✅ | → 识别语言 |
| `parameters.diarization_enabled` | ✅ | → 说话人分离 |
| `parameters.speaker_count` | ❌ 忽略 | 说话人数上限为服务级配置（`--speaker-max`），不支持按请求覆盖 |
| `parameters.channel_id` | ❌ | 单声道，固定 0 |
| `disfluency_removal_enabled` / `special_word_filter` / `timestamp_alignment_enabled` | ❌ 忽略 | 无对应能力 |

> ⚠️ `file_urls` 必须本服务**可访问**；默认禁止私网/回环地址（SSRF 防护），可用 `--compat-fetch-allow-private` 放开（仅内网可信环境）。

响应：`{"output":{"task_status":"PENDING","task_id":"<id>"},"request_id":"<rid>"}`

## 轮询

`POST|GET /tasks/{task_id}`：

```json
{ "output":{"task_id":"<id>","task_status":"SUCCEEDED",
    "results":[{"file_url":"https://…/a.wav",
                "transcription_url":".../tasks/<id>/transcription/0",
                "subtask_status":"SUCCEEDED"}],
    "task_metrics":{"TOTAL":1,"SUCCEEDED":1,"FAILED":0}} }
```
`task_status`：`PENDING`/`RUNNING`/`SUCCEEDED`/`FAILED`（多 file_urls 时聚合）。结果在 `transcription_url`（二跳）。

> 反代/容器部署时用 `--compat-external-base-url` 指定 `transcription_url` 外部基址；未配置时按 `X-Forwarded-Proto/Host` 或请求地址推导。
> 任务注册表仅内存保存（带 TTL）：服务重启后未取结果的 task_id 将查询不到（404），需重新提交。

## 二跳转写结果

`GET /tasks/{task_id}/transcription/{idx}`，时间单位**毫秒**：

```json
{ "file_url":"https://…/a.wav",
  "transcripts":[{"channel_id":0,"content_duration_in_milliseconds":8470,"text":"识别全文",
    "sentences":[{"begin_time":0,"end_time":3200,"text":"…","sentence_id":1,"speaker_id":0,
                  "words":[{"begin_time":0,"end_time":200,"text":"你","punctuation":""}]}]}] }
```

**示例**：
```python
import dashscope
dashscope.base_http_api_url = "http://localhost:8765/compat/dashscope/api/v1"
dashscope.api_key = "sk-xxx"
from dashscope.audio.asr import Transcription
task = Transcription.async_call(model="paraformer-v2",
        file_urls=["https://example.com/a.wav"], language_hints=["zh"])
result = Transcription.wait(task=task.output.task_id)   # SDK 内部轮询 + 取 transcription_url
print(result.output)
```

## 实时识别

```
WS /inference
```

Paraformer realtime（standard 模式需 `--enable-stream`；vLLM 模式 `--serve-mode vllm` 下随 `--enable-dashscope-api` 自动挂载，无需 `--enable-stream`）。ws base = `ws://<host>:8765/compat/dashscope/api-ws/v1`。`header/payload` 信封：

1. 客户端 → `run-task`：`{"header":{"action":"run-task","task_id":"<uuid>","streaming":"duplex"},"payload":{"parameters":{"format":"pcm","sample_rate":16000,"language_hints":["zh"]}}}`
2. 服务端 → `task-started`
3. 客户端 → 二进制 PCM 帧（~100ms/帧）
4. 服务端 → 每句 `result-generated`：`payload.output.sentence` 含 `sentence_id`/`begin_time`/`end_time`(ms)/`text`/`sentence_end:true`/`words[]`。`sentence_id` 每个任务从 1 递增，同一句的中间结果与最终结果共用编号；连接复用时新任务重新从 1 开始。
5. 客户端 → `finish-task` → 服务端 → `task-finished`
6. 同一连接可再发 `run-task` 起新任务（连接复用）

> **能力与限制**：取决于运行模式——**standard**（VAD-offline）只产整句 `result-generated`（`sentence_end:true`），不产中间结果（`sentence_end:false`）；**vLLM**（`--serve-mode vllm`，原生流式）在句内逐步下发中间 `result-generated`（`sentence_end:false`，累计文本，`begin_time`/`end_time`=null、不带 `words`），句末再发 `sentence_end:true` 整句。DashScope 中间结果语义本就累计，与 vLLM partial 天然契合、干净直发（非 best-effort）。

---

## Qwen Realtime

```text
ws://<host>:8765/compat/dashscope/api-ws/v1/realtime?model=qwen3-asr-flash-realtime
```

转写使用启动时加载的模型，无需百炼密钥或云端额度。上面的默认别名还可加快照后缀 `-2025-10-27` 或 `-2026-02-10`。其他名称会收到 `invalid_model`，连接以 1008 关闭。使用 DashScope Python SDK 时，URL 去掉查询部分，将别名作为 `model` 单独传入。

收到 `session.created` 后可先更新配置，省略的字段沿用已有值。语言提示需使用有效的语言字符串。首次连接时省略 `language` 即可让后端自动识别。以下是一次手动提交的示例。

```json
{"event_id":"c1","type":"session.update","session":{"input_audio_format":"pcm","sample_rate":16000,"input_audio_transcription":{"language":"zh"},"turn_detection":null}}
```

- 等待 `session.updated`。用 `input_audio_buffer.append` 的 `audio` 字段发送 Base64 音频。仅支持单声道小端有符号 PCM16（`pcm` 或 `pcm16`），采样率为 16000 Hz（默认）或 8000 Hz，暂不支持 Opus。解码后单帧默认上限 2 MiB。坏帧和超限帧分别返回 `invalid_value` 和 `frame_too_large`，此前的音频仍保留。
- **手动模式**（`turn_detection: null`）。有音频时，每次 `input_audio_buffer.commit` 依次收到一组 `input_audio_buffer.committed`、`conversation.item.created`、`conversation.item.input_audio_transcription.completed`。内部断句会合并。提交静音得到空文本，空缓冲提交返回 `input_audio_buffer_commit_empty`。
- **自动模式**（默认）。可设置 `turn_detection` 为 `{"type":"server_vad","silence_duration_ms":400}`，尾静音范围为 200–2000 ms。自动提交前会发出语音起止事件。此时对待处理音频手动提交会返回 `invalid_value`。vLLM 还可发送 `conversation.item.input_audio_transcription.text`，每次用 `text + stash` 替换预览，最终以 `transcript` 为准。
- 用 `item_id` 关联同一条消息，创建事件对应字段为 `item.id`，`previous_item_id` 指向上一条。发送 `session.finish` 后，剩余语音先完成转写，再收到 `session.finished` 并正常关闭。没有剩余语音时只返回 `session.finished`。已提交的识别任务失败时会收到 `…failed`，连接以 1011 关闭。
- 自动断句后，即使客户端继续发送全零静音帧，也可以用 `session.update` 切换到手动模式。静音计入时间轴，不带入下一次提交。
- 有待识别语音或手动模式尚未提交时，更新会返回 `invalid_config` 并保留原音频。为避免丢失短语音，standard 模式会保留缓冲中的非零样本，麦克风底噪也可能使更新被拒绝。vLLM 按语音段是否结束判断。
- 空闲时配置非法会以 1008 关闭。检测阈值和前置补偿由本地后端决定。仅回显显式指定的语言，不生成情绪标签。

协议参考百炼的[客户端事件](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-client-events)和[服务端事件](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-server-events)，本地支持范围以上述说明为准。

---

## 错误码

DashScope 风格 `{"code","message","request_id"}`：

| HTTP | code | 场景 |
|------|------|------|
| 400 | `InvalidParameter` | 缺 X-DashScope-Async、file_urls 为空/超 16 个 |
| 401 | `InvalidApiKey` | 鉴权失败 |
| 404 | `UNKNOWN_TASK` | task_id 不存在/已过期/服务重启后丢失 |
| 子任务 | `FAILED` + code | 下载失败/SSRF 拒绝/转写失败/队列繁忙（`Throttling`）（在 `results[].subtask_status`）|

> 需本地文件上传/HTTP 流式见 [OpenAI 兼容接口](openai.md)；与原生 v2 的取舍见[兼容接口概览](../compat.md#与原生-v2-的取舍)。
