# 基础接口（v2）

[← API v2 概览](../v2.md) ｜ **中文** | [English](basics_EN.md)

服务探活、能力声明与认证约定。所有接口以 `/v2` 为前缀，默认地址 `http://127.0.0.1:8765`。

[可运行示例：同步转写、异步任务与实时推流](../../../asr-service/scripts/e2e/README.md#三条最小集成示例)

## 目录

- [认证](#认证)
- [服务入口 `GET /`](#服务入口)
- [服务状态](#服务状态)
  - [健康检查 `GET /v2/health`](#健康检查)
  - [能力查询 `GET /v2/capabilities`](#能力查询)
  - [部署策略 `GET /v2/policy`](#部署策略)

---

## 认证

服务配置了 API 密钥时（启动参数 `--api-key` / 配置文件 `api_key` / 环境变量 `ASR_API_KEY`，详见[配置文档](../../configuration.md)），**离线转写和任务接口**要求携带 Bearer Token，否则返回 `401`：

```bash
curl -H "Authorization: Bearer $ASR_API_KEY" http://127.0.0.1:8765/v2/tasks
```

- `GET /health`、`GET /capabilities` 不要求认证（探活用）。
- 实时转写 WebSocket 的鉴权方式见[转写 · 鉴权](transcription.md#鉴权)。
- 说话人管理 `/v2/speakers*` **全部端点强制 Bearer 认证**（服务端未配置 `api_key` 时声纹库整体不可用），见[说话人管理](speakers.md#声纹库接口)。
- `GET /v2/policy` 沿用任务接口的鉴权规则。未配置密钥时，任务和策略接口免认证，声纹库不可用。

## 服务入口

```
GET /
```

主服务启用 Web UI（`--web`）并成功挂载文件页后返回 `307`，跳转到 `/web-ui`。关闭网页或入口资源缺失时返回服务索引 JSON。[独立网页宿主](../../webui.md#部署方式)只有网页路由，业务接口由同源代理转发。

```json
{
  "service": "Qwen3-ASR Service",
  "version": "2.0.0",
  "mode": "standard",
  "health": "/v2/health",
  "capabilities": "/v2/capabilities",
  "web_ui": "未启用，启动加 --web 开启 / disabled, start with --web"
}
```

## 服务状态

### 健康检查

```
GET /v2/health
```

```json
{
  "status": "ready",
  "mode": "standard",
  "device": "cuda",
  "model_size": "0.6b",
  "align_enabled": true,
  "punc_enabled": false,
  "speaker_enabled": false,
  "speaker_db_enabled": false,
  "asr_backend": "qwen_asr",
  "vad_backend": "pytorch",
  "punc_backend": "disabled",
  "config_file": "config.yaml",
  "capabilities": {
    "mode": "standard",
    "offline_api": true,
    "task_history": {"paged": true, "intent": true, "policy": true},
    "word_timestamps": true,
    "speaker_labels": false,
    "speaker_identification": false,
    "audio_tagging": false,
    "scene": false,
    "stream": {
      "enabled": true,
      "backend": "vad-offline",
      "language_hint": true,
      "chunk_size_tunable": false,
      "scene_preset_tunable": false,
      "path": "/v2/asr/stream",
      "partial_results": false,
      "word_timestamps": true,
      "speaker_labels": false,
      "scene": false
    }
  }
}
```

| 字段 | 说明 |
|------|------|
| status | 服务状态，`ready` 表示就绪（未就绪时返回 503） |
| mode | 运行模式：`standard` / `vllm` / `remote` |
| device | 运行设备：`cuda` / `cpu` |
| model_size | ASR 模型大小：`0.6b` / `1.7b` |
| align_enabled | 当前装配是否支持离线词时间，包括显式配置的远端词时间 |
| punc_enabled | standard 和 remote 表示加载本地恢复模型，vLLM 表示原生标点 |
| speaker_enabled | 是否启用说话人分离（`enable_speaker`） |
| speaker_db_enabled | 声纹库是否可用（启用且 model_tag 一致） |
| asr_backend | ASR 后端：`qwen_asr` / `openvino` / `vllm` / `remote` |
| vad_backend | VAD 后端：`pytorch` / `onnx` |
| punc_backend | 标点后端：`pytorch` / `onnx` / `disabled` |
| config_file | 本次生效的配置文件名（`null` = 未加载配置文件） |
| capabilities | 服务能力摘要，与 `GET /capabilities` 一致 |

> vLLM 模式下，离线对齐看 `align_enabled`，实时词级时间戳看 `stream.word_timestamps`。

### 能力查询

```
GET /v2/capabilities
```

以下示例使用 standard 的 Qwen Transformers 后端，开启两种兼容协议和整句实时，未启用 ITN。同为 standard 的 OpenVINO 后端不支持场景提示和热词，详见[离线增强支持范围](../../deployment.md#离线转写增强实验性)。

```json
{
  "mode": "standard",
  "offline_api": true,
  "languages_auto": true,
  "features": {
    "vad": {"native": false, "auxiliary": "fsmn", "can_disable": false},
    "punctuation": {"native": true, "auxiliary": null, "can_disable": false},
    "word_timestamps": {"native": true, "auxiliary": "aligner", "can_disable": true},
    "context": {"native": true, "auxiliary": null, "can_disable": true},
    "hotwords": {"native": false, "auxiliary": "context", "can_disable": true},
    "itn": {"native": false, "auxiliary": null, "can_disable": true},
    "speaker_labels": {"native": false, "auxiliary": "speaker", "can_disable": true},
    "partial_results": {"native": false, "auxiliary": null, "can_disable": false}
  },
  "compat": {"openai": true, "dashscope": true, "realtime": true, "realtime_partial": false,
             "realtime_protocols": ["openai", "paraformer", "qwen"]},
  "task_history": {"paged": true, "intent": true, "policy": true},
  "word_timestamps": true,
  "speaker_labels": true,
  "speaker_identification": false,
  "audio_tagging": true,
  "scene": true,
  "stream": {
    "enabled": true,
    "backend": "vad-offline",
    "language_hint": true,
    "chunk_size_tunable": false,
    "scene_preset_tunable": true,
    "path": "/v2/asr/stream",
    "partial_results": false,
    "word_timestamps": true,
    "speaker_labels": true,
    "scene": true
  },
  "defaults": {
    "max_segment": 5, "max_end_silence_ms": 800, "max_segment_sec": 12,
    "speaker_threshold": 0.5, "speaker_id_threshold": 0.45, "speaker_id_margin": 0.1,
    "energy_floor_dbfs": -50.0, "snr_min_db": 6.0
  }
}
```

| 字段 | 说明 |
|------|------|
| word_timestamps | 当前装配能否为离线转写生成词级时间。实时能力见 `stream.word_timestamps`。 |
| speaker_labels | 说话人分离是否启用（离线能力；实时能力见 `stream.speaker_labels`） |
| speaker_identification | 声纹库真名识别是否可用（登记 / identify / 转写联动） |
| audio_tagging | 音频标注是否启用（`--enable-audio-tagging`，决定 `POST /v2/audio/tag` 是否可用） |
| scene | 场景识别是否启用（决定离线 `segments[].scene` 与实时 `scene` 消息是否产出） |
| stream.enabled | 实时端点是否已挂载（standard 和 remote 需 `--enable-stream`，vLLM 恒开） |
| compat | `openai`、`dashscope` 表示实际挂载的 HTTP 接口。`realtime` 表示至少一个兼容 WS 可用，`realtime_partial` 表示已挂载的兼容 WS 支持句中增量。 |
| compat.realtime_protocols | 已挂载的实时兼容协议。OpenAI 开关启用 `openai`，DashScope 开关同时启用 `paraformer` 和 `qwen`。未挂载时为空列表。 |
| stream.language_hint | 实时后端是否接受语言提示。远端增量仅自动识别。提示不保证最终语种。 |
| stream.chunk_size_tunable | 能否通过 `start.chunk_size_sec` 调整解码块长。仅 `vllm-native` 支持，范围 0.5 至 5 秒，含两端。 |
| stream.scene_preset_tunable | 能否通过 `start.scene_preset` 调整场景预设。需整句后端启用场景识别，可选名称见 `scene_presets`。 |
| task_history | `paged` 支持[分页与搜索](tasks.md#分页与搜索)，`intent` 支持[区分取消与删除](tasks.md#取消--删除任务)，`policy` 支持[读取部署策略](#部署策略)。各项仅在明确为 `true` 时使用。 |
| stream.backend | `vad-offline` / `remote-qwen-streaming` / `vllm-native` |
| stream.max_sessions | 实时会话并发上限（关闭时为 0，远端增量 demo 固定为 1） |
| stream.partial_results | 是否产生中间结果 `partial`（vad-offline 后端为 false） |
| stream.word_timestamps | `final` 能否附带词时间。仅 standard 加载对齐器时支持 |
| stream.speaker_labels | 实时 `final` 是否带说话人标签 |
| stream.scene | 实时连接是否下发场景切换消息 `scene`（需音频标注 + 场景识别启用） |
| defaults | 可覆盖参数（实时 `start` 字段 / 离线 Form 字段）的当前生效默认值，反映实际配置；Web UI 用于数值框占位提示 |

### 按模式选择能力

`GET /v2/health` 的 `capabilities` 与 `GET /v2/capabilities` 相同。Python 的 `service.capabilities` 提供相同的离线声明。实时连接读取 `session.created.capabilities`，其中的 `features` 对应 HTTP 的 `stream.features`。未挂载实时端点时 `stream.enabled=false`。

| 处理方式 | 语音边界 | 标点 | 词时间 | 说话人标签 | 句中结果 |
| --- | --- | --- | --- | --- | --- |
| standard 离线 | FSMN | 原生，可选本地补齐 | CUDA 加载对齐器后可用 | 可选 | 无 |
| vLLM 离线 | Silero 确认人声，分离说话人时另用能量 VAD | 原生 | 加载对齐器后可用 | 可选 | 无 |
| remote 离线 | FSMN | 上游返回，可选本地补齐 | 上游返回或本地独立对齐 | 可选 | 无 |
| standard 整句实时 | FSMN | 原生，可选本地补齐 | 随对齐器 | 可选，短句可能暂时无法归簇 | 无 |
| remote 整句实时 | FSMN | 上游返回，可选本地补齐 | 无 | 无 | 无 |
| vLLM 增量实时 | 能量端点与 Silero 人声确认 | 原生 | 无 | 无 | 有 |
| remote 增量实时 | 能量端点与 FSMN 人声确认 | 独立 streaming 服务 | 无 | 无 | 有，限一个会话 |

离线 `features` 和实时 `stream.features` 都描述 `vad`、`punctuation`、`word_timestamps`、`speaker_labels` 和 `partial_results`。离线还提供 `context`、`hotwords` 和 `itn`。每项能力包含三个字段。以远端开启独立对齐为例，`features.word_timestamps` 可能为

```json
{"native": null, "auxiliary": "aligner", "can_disable": true}
```

- `native` 表示转写后端本身能否返回该能力。`null` 表示上游能力未确认。`/models` 只能确认模型别名。远端离线的 `languages_auto=false` 表示网关无法承诺自动识别语种，仍会接收有效的语种结果。
- `auxiliary` 列出已装配的补充来源，可能是 `fsmn`、`energy`、`punc`、`aligner` 或 `speaker`。关闭或加载失败时为 `null`。本地 Qwen 后端与补齐路径可以共用同一个对齐器。
- 使用[离线转写增强](transcription.md#离线转写增强实验性)前，检查 `features.context.native` 是否为 `true`（场景提示）、`features.hotwords.auxiliary` 是否为 `context`（通过提示传入热词）、`features.itn.auxiliary` 是否为 `wetext`（中文阅读稿）。旧服务缺少某项时，按该项不可用处理。
- vLLM 的 `vad.auxiliary` 在离线未装配说话人时为 `silero`，装配说话人或使用增量实时模式时为 `silero+energy`。
- 远端增量的 `stream.features.vad.auxiliary` 由 `energy` 变为 `fsmn+energy`。复用网关现有的 FSMN 权重，离线和远端整句仍为 `fsmn`。
- `can_disable` 表示调用方能否保证关闭该项。词时间和说话人可通过 `with_words=false`、`diarize=false` 省略。后者跳过 vLLM 离线的说话人 VAD，仍检查是否有人声。`with_punc=false` 只停用本地恢复，保留模型原有标点。实时端点检测与增量模式由部署决定。

装配信息不会因某个片段失败而改变。本次是否有词时间和标签看各段字段，缺失原因结合[请求选项](transcription.md#提交-asr-任务)和[结果提示](tasks.md#结果结构)判断。

### 部署策略

先检查 `task_history.policy`。v1 和旧版 v2 未声明此能力时，保留期和自动登记策略均未知。已支持的服务即使关闭持久化也可查询。启用鉴权时提供下列请求头，否则可省略。

```bash
curl -fsS -H "Authorization: Bearer $ASR_API_KEY" http://127.0.0.1:8765/v2/policy
```

| 字段 | 说明 |
| --- | --- |
| `task_persistence` | 当前服务是否接入任务持久化库 |
| `task_retention_days` | 未持久化时为 `null`，`0` 表示不自动清理，正数表示启动时按终态完成时间清理超过该天数的记录 |
| `task_result_ttl_seconds`、`task_cleanup_interval_seconds` | 终态结果在内存中的保留秒数和清理扫描间隔秒数 |
| `max_upload_bytes` | 单个上传文件的字节上限。代理还可能限制整个请求体 |
| `speaker_auto_enroll`、`stream_speaker_auto_enroll` | 离线、实时声纹识别各自的自动登记开关 |
| `speaker_store_audio` | 手动登记或追加声纹样本时是否保存音频 |

对应声纹能力未装配时，相应开关返回 `null`。任务服务未就绪时返回 `503`。该接口只读，仅返回表中字段。
