# 任务管理（v2）

[← API v2 概览](../v2.md) ｜ **中文** | [English](tasks_EN.md)

通过 [`POST /v2/asr`](transcription.md#提交-asr-任务) 创建任务后，可按编号查询进度、读取结果或请求取消。[`POST /v2/asr/sync`](transcription.md#同步转写) 和 Python `service.transcribe` 直接返回[转写结果](#结果结构)，不产生任务记录。Python 任务示例见[开发指南](../../development.md#在-python-中调用离线流程)。

长音频示例使用 `jq` 提取编号。启用鉴权时给每条命令加 `-H "Authorization: Bearer $ASR_API_KEY"`。

```bash
base=http://127.0.0.1:8765/v2
task_id=$(curl -fsS "$base/asr" -F file=@meeting.wav -F language=zh -F diarize=true | jq -er .task_id)
curl -fsS "$base/tasks/$task_id"  # 重复查询，completed 后读取 result
```

## 目录

- [获取任务列表 `GET /v2/tasks`](#获取任务列表)
- [查询任务详情 `GET /v2/tasks/{task_id}`](#查询任务详情)
  - [结果结构](#结果结构)
  - [音频标注增量字段](#音频标注增量字段)
- [取消 / 删除任务 `DELETE /v2/tasks/{task_id}`](#取消--删除任务)
- [任务持久化对 API 的影响](#任务持久化对-api-的影响)

---

## 获取任务列表

```
GET /v2/tasks
```

```bash
# 全部活动任务
curl http://127.0.0.1:8765/v2/tasks

# 按状态筛选
curl http://127.0.0.1:8765/v2/tasks?status=processing

# 合并历史任务（需开启任务持久化 enable_task_store）
curl "http://127.0.0.1:8765/v2/tasks?history=true&limit=20"
```

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| status | string | null | 筛选状态：`pending` / `processing` / `completed` / `failed` / `cancelled` |
| history | bool | false | 合并持久化库中的历史任务（未开启 `enable_task_store` 时无效果） |
| limit | int | 50 | `history=true` 时返回的最大条数 |

响应（按创建时间倒序，不含识别结果）：

```json
{
  "total": 2,
  "tasks": [
    {
      "task_id": "550e8400-...",
      "status": "completed",
      "progress": 1.0,
      "language": null,
      "wav_name": "meeting.mp3",
      "created_at": "2026-06-04T10:30:00",
      "finished_at": "2026-06-04T10:31:00",
      "error": null
    },
    {
      "task_id": "660e8400-...",
      "status": "processing",
      "progress": 0.45,
      "language": "zh",
      "wav_name": "interview.wav",
      "created_at": "2026-06-04T10:31:00",
      "finished_at": null,
      "error": null
    }
  ]
}
```

## 查询任务详情

```
GET /v2/tasks/{task_id}
```

响应（完成）：

```json
{
  "task_id": "550e8400-...",
  "status": "completed",
  "progress": 1.0,
  "result": {
    "segments": [
      {
        "start": 0.0,
        "end": 3.2,
        "text": "甚至出现交易几乎停滞的情况。",
        "words": [
          {"text": "甚", "start": 0.0, "end": 0.15},
          {"text": "至", "start": 0.15, "end": 0.30}
        ]
      }
    ],
    "full_text": "甚至出现交易几乎停滞的情况。",
    "language": null,
    "align_enabled": true,
    "punc_enabled": true
  },
  "error": null,
  "wav_name": "meeting.mp3",
  "created_at": "2026-06-04T10:30:00",
  "finished_at": "2026-06-04T10:31:00"
}
```

- 任务状态流转：`pending` → `processing` → `completed` / `failed` / `cancelled`。
- 任务不存在时返回 200，`status` 为 `not_found`。
- 开启任务持久化后，内存中已过期/重启前的历史任务会从持久化库兜底返回（含 `result`）。

### 结果结构

`result` 为离线转写产出，字段如下：

| 字段 | 说明 |
|------|------|
| `segments[]` | 句级结果数组，每段含 `start` / `end`（秒）、`text` |
| `segments[].words` | 可选词数组，每项含 `text` 和相对音频起点的 `start`、`end`（秒）。关闭词时间或该段无法对齐时省略 |
| `full_text` | 全文拼接 |
| `language` | 归一化的语种提示或后端回填的语种，未提供时可为 `null` |
| `align_enabled` | 当前配置具备词时间能力。各段实际输出以 `words` 为准 |
| `punc_enabled` | 保留原含义。standard 和 remote 表示本地标点恢复模型已加载，vLLM 表示原生标点能力。实际文本可能已自带标点 |
| `warnings` | 可选、去重的参数名数组。`with_words`、`with_punc`、`diarize` 等表示请求未完全满足，也可能是已启用的步骤运行失败。结合[装配声明](basics.md#按模式选择能力)及分段判断。正常未命中声纹仍保留匿名标签。两个声纹阈值沿用同一提示 `speaker_id_threshold/margin` |

standard 识别部分失败时，`warnings` 包含 `asr`，失败段保留 `[识别失败]` 及时间范围，`full_text` 仅包含成功的正文。若发生识别错误且没有可用正文，任务失败，同步接口返回 500。正常静音仍返回成功的空结果。

开启说话人分离（`enable_speaker`）后 `result` 增量字段（关闭时不出现，语义详见[说话人管理](speakers.md#说话人分离与声纹识别)）：

- `segments[].speaker`：匿名标签 `A`/`B`/`C`…（按首次开口顺序）。没有重叠的说话人窗口时省略。正时长语句缺少标签时，`warnings` 包含 `diarize`，其他语句保留已有标签。零时长语句无法参与投票，单独缺少这类标签不会触发提示。
- 本地 vLLM 启用分离时会在换人停顿处切分音频。三种后端有词时间时，同一句内的明确换人都会在词边界分段，词时间始终相对录音起点。无词时间时段边界可能包含静音，覆盖多位说话人的段省略标签。若某位说话人没有对应正文，也会提示 `diarize`。顶层 `speakers` 仍列出分离出的簇。
- `segments[].speaker_name`：声纹命中时的真名（仅 `identify_speakers=true` 且命中）；
- `segments[].speaker_id` 在请求 `return_speaker_id=true` 且命中或登记声纹时返回。
- 顶层 `speakers`：说话人列表——纯分离时为 `["A","B"]`；声纹识别时升级为映射表
  `[{"label","speaker_id","name","score","auto_enrolled"?}]`（未命中条目 `speaker_id`/`name` 为 `null`）。

### 音频标注增量字段

开启音频标注（`--enable-audio-tagging`）后 `result` 新增以下**可选**字段（未开启时不出现）：

- 顶层 `audio_events`：按起止时间聚合的事件段数组（**非逐窗**），每段
  `{"label","start_ms","end_ms","confidence"}`——`label` 为 AudioSet 类别，`start_ms`/`end_ms` 为毫秒，`confidence` 为该段内最大概率；
- `segments[].scene`：该段主场景字符串，取值 `silence`/`speech`/`singing`/`music`/`other`（或自定义桶），仅在场景识别（`scene_enable`）开启时存在；
- `segments[].scene_scores`：该段各场景桶的平均概率分布 `{bucket: prob}`，**各桶独立置信度**（不归一到 1，能体现「说话+背景音乐」并存，如 `{"speech":0.62,"music":0.31}`）。
- 提交时可加表单参数 `scene_preset`（`balanced`/`live`/`music`）按请求覆盖场景判定预设。

```json
"segments": [{"start": 0.31, "end": 11.76, "text": "...", "scene": "speech",
              "scene_scores": {"speech": 0.62, "music": 0.31, "singing": 0.03}}],
"audio_events": [{"label": "Speech", "start_ms": 0, "end_ms": 25920, "confidence": 0.897}]
```

## 取消 / 删除任务

```
DELETE /v2/tasks/{task_id}
```

仅在要取消上面示例中仍在排队或处理的任务时执行。若任务已从内存过期，仅存于持久化库，DELETE 会删除历史记录。

```bash
curl -fsS -X DELETE "$base/tasks/$task_id"
curl -fsS "$base/tasks/$task_id"
```

响应：

```json
{"task_id": "550e8400-...", "status": "cancelled", "message": "任务已取消"}
```

| 任务状态 | 行为 | 返回 `status` |
|---------|------|--------------|
| `pending` | 立即取消 | `cancelled` |
| `processing` | 已请求取消，当前推理退出后再停止。查询终态时可能有部分结果 | `cancelled` |
| `completed` / `failed` / `cancelled` | 不改变状态 | `already_completed` / `already_failed` / `already_cancelled` |
| 仅存在于持久化库的历史任务 | **删除该条记录**（需开启 `enable_task_store`） | `deleted` |
| 不存在 | - | `not_found` |

## 任务持久化对 API 的影响

开启 `enable_task_store` 后（见[配置文档](../../configuration.md#离线任务持久化tasksdb)）：

- **结果跨重启可查**：`GET /tasks/{id}` 对重启前完成的任务仍返回完整 `result`（内存未命中时查持久化库）。
- **重启收口**：服务重启时，上次未完成（`pending` / `processing`）的任务被标记为 `failed`，`error` 为 `"service restarted"`，**不会自动重跑**。
- **历史查询**：`GET /tasks?history=true&limit=N` 合并返回库内历史任务。
- **历史删除**：`DELETE /tasks/{id}` 对仅存在于库内的历史任务执行记录删除（返回 `deleted`）。
- **过期清理**：终态超过 `task_retention_days`（默认 7 天）的记录在服务启动时被清理。

未开启时（内置默认）：任务仅存于内存，终态结果保留 1 小时后清理，重启即丢失。
