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

---

## 认证

服务配置了 API 密钥时（启动参数 `--api-key` / 配置文件 `api_key` / 环境变量 `ASR_API_KEY`，详见[配置文档](../../configuration.md)），**离线转写和任务接口**要求携带 Bearer Token，否则返回 `401`：

```bash
curl -H "Authorization: Bearer sk-your-key-here" http://127.0.0.1:8765/v2/tasks
```

- `GET /health`、`GET /capabilities` 不要求认证（探活用）。
- 实时转写 WebSocket 的鉴权方式见[转写 · 鉴权](transcription.md#鉴权)。
- 说话人管理 `/v2/speakers*` **全部端点强制 Bearer 认证**（服务端未配置 `api_key` 时声纹库整体不可用），见[说话人管理](speakers.md#声纹库接口)。
- 未配置密钥时所有接口免认证。

## 服务入口

```
GET /
```

启用 Web UI（`--web`）时 `307` 重定向到 `/web-ui`；否则返回服务索引 JSON（指向 `health` / `capabilities`），不会空白或 404。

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

以下节选展示 standard 同时开启两种兼容协议和整句实时的情况。

```json
{
  "mode": "standard",
  "offline_api": true,
  "languages_auto": true,
  "features": {
    "vad": {"native": false, "auxiliary": "fsmn", "can_disable": false},
    "punctuation": {"native": true, "auxiliary": null, "can_disable": false},
    "word_timestamps": {"native": true, "auxiliary": "aligner", "can_disable": true},
    "speaker_labels": {"native": false, "auxiliary": "speaker", "can_disable": true},
    "partial_results": {"native": false, "auxiliary": null, "can_disable": false}
  },
  "compat": {"openai": true, "dashscope": true, "realtime": true, "realtime_partial": false,
             "realtime_protocols": ["openai", "paraformer", "qwen"]},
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

`features` 和 `stream.features` 分别按 `vad`、`punctuation`、`word_timestamps`、`speaker_labels`、`partial_results` 返回以下三个字段。以远端开启独立对齐为例，`features.word_timestamps` 可能为

```json
{"native": null, "auxiliary": "aligner", "can_disable": true}
```

- `native` 表示转写后端本身能否返回该能力。`null` 表示上游能力未确认。`/models` 只能确认模型别名。远端离线的 `languages_auto=false` 表示网关无法承诺自动识别语种，仍会接收有效的语种结果。
- `auxiliary` 列出已装配的补充来源，可能是 `fsmn`、`energy`、`punc`、`aligner` 或 `speaker`。关闭或加载失败时为 `null`。本地 Qwen 后端与补齐路径可以共用同一个对齐器。
- vLLM 的 `vad.auxiliary` 在离线未装配说话人时为 `silero`，装配说话人或使用增量实时模式时为 `silero+energy`。
- 远端增量的 `stream.features.vad.auxiliary` 由 `energy` 变为 `fsmn+energy`。复用网关现有的 FSMN 权重，离线和远端整句仍为 `fsmn`。
- `can_disable` 表示调用方能否保证关闭该项。词时间和说话人可通过 `with_words=false`、`diarize=false` 省略。后者跳过 vLLM 离线的说话人 VAD，仍检查是否有人声。`with_punc=false` 只停用本地恢复，保留模型原有标点。实时端点检测与增量模式由部署决定。

装配信息不会因某个片段失败而改变。本次是否有词时间和标签看各段字段，缺失原因结合[请求选项](transcription.md#提交-asr-任务)和[结果提示](tasks.md#结果结构)判断。
