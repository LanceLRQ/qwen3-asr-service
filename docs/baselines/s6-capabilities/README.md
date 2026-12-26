# S6 能力选择、补齐和降级验收

2026-12-26，`feature/asr-capability-evolution`，以 S5 的 `d7a7be7` 为比较起点。使用独立测试目录和回环端口，复用 RTX 3090 24 GiB、Python 3.12.3 和 [S1 权重](../s1-standard-gpu/weights.sha256)。standard 为 torch 2.5.1+cu121、transformers 4.57.6、FunASR 1.3.1，vLLM 为 0.14.0、torch 2.9.1。两套环境均为 qwen-asr 0.0.6。vLLM 启动时有本地模型路径不符合远端仓库名格式、分词器正则等依赖提示，离线权重加载和推理成功。测试结束后单独清理了 streaming demo 遗留的推理子进程。

[离线记录](offline.json)包含 30 组样本、四入口结果摘要、组件调用次数和分句对照。[实时记录](realtime.json)包含 14 次开关验证、48 个场景的事件统计及 4 次连续提交。原生、OpenAI、DashScope 的结果按各自协议解析，省略请求 ID、凭据和每帧的重复字段。

## 逐项验收

在 `asr-service/` 运行全量测试。本机 Python 3.12.13 用 `python -m pytest -p no:cacheprovider -o addopts='' -q --tb=short -ra`，服务器用 `python -m pytest -ra --tb=short`。两边各有 1,434 项通过，无跳过，服务器覆盖率 85%。兼容接口保留已有的公开失败原因，内部异常由任务层统一脱敏。

| 计划 | 通过条件与证据 |
| --- | --- |
| S6-01 装配 | [六种组合](#离线对照)核对 `features`、实际词和标签。Python 读取同一离线装配，健康检查与能力查询相等，WS 握手逐项匹配实时声明。远端离线两项全开时，实时仍无词时间和说话人。 |
| S6-01 不可用 | [启动测试](../../../asr-service/tests/unit/api/test_main_serve_mode.py)与[远端测试](../../../asr-service/tests/unit/api/test_remote_asr.py)覆盖模型加载失败、协议挂载、原生标点和未确认的上游。单次失败或缺项不改写全局能力。 |
| S6-02 上游格式 | [实测样例](verbose.json)来自本项目 OpenAI 兼容接口。顶层 `language` 为 `en`，`words[].word/start/end` 使用上传音频相对秒数。[适配器测试](../../../asr-service/tests/unit/engines/test_asr_contract.py)拒绝猜测毫秒、错误字段和无效词条。原有 Qwen 前缀、纯文本仍可用。 |
| S6-02 逐块补齐 | [双块用例](../../../asr-service/tests/unit/pipeline/test_native_results.py)分别让第二块缺失、倒序、越界、正文不符、覆盖不全或起点为负。第一块补齐 0 次，第二块满足条件时 1 次。语种按结构化字段、前缀、提示取值。无语种时保留原生有效词，缺词块不调模型。分句后再验，失败只影响对应块。 |
| S6-03 标点 | 同组中英文用例检查已有标点、全部缺失、混合、关闭、恢复异常和恢复无效。两块完整或关闭时恢复 0 次，混合 1 次，两块都缺 2 次。保留右引号、小数点和原有符号。恢复改变正文时舍弃恢复结果。 |
| S6-03 融合 | [整句流程](../../../asr-service/tests/unit/pipeline/test_remote_offline.py)和 [vLLM 测试](../../../asr-service/tests/unit/runtime/test_vllm_offline.py)覆盖英文词界、中文拼接、空白、部分对齐失败。按最终文本校验词时间，全文与分段对应。 |
| S6-04 组件边界 | [替身测试](../../../asr-service/tests/integration/test_ws_stream.py)替换 VAD、标点和说话人，验证路由、请求和结果结构。离线 VAD 与实时事件用毫秒，词时间和说话人滑窗用秒。模型和锁只由适配器持有。 |
| S6-04 隔离 | [并发和释放测试](../../../asr-service/tests/unit/engines/test_streaming_vad_engine.py)覆盖共享推理互斥、独立缓存、重复冲刷、提交后续传。真机 300 / 1500 ms 分别产生 3 / 2 个语音区间，交错输入与分开输入的事件逐个相等。离线前后区间均为 `[910,3030]`、`[3850,6050]`、`[6900,8870]` ms。 |
| S6-05 离线 | [四入口测试](../../../asr-service/tests/integration/test_offline_entries.py)保留 S5 的 48 例，再用 4 个入口交叉 8 个场景，共 80 例。分别注入对齐、标点、说话人、三项同时失败，另测成功、静音、关闭和未装配。每个受影响选项只提示一次，正文与其他有效项保留。 |
| S6-05 实时和兼容 | [WS 集成测试](../../../asr-service/tests/integration/test_ws_stream.py)区分 `params_ignored`、`auxiliary_failed` 与主转写失败，检查正常分句和尾句均不重放。兼容层不将提示翻译成 final。[错误矩阵](../../../asr-service/tests/unit/api/test_s204_remote_failures.py)以 4 个端点覆盖 7 种失败，检查状态、脱敏、调用次数和文件释放。另用真实上游核对[七个入口的失败响应](#主转写失败)。协议限制和请求见[对照表](../../api/compat.md#字段和降级反馈)。 |
| S6-06 回归 | 六种离线装配、ASR / VAD / 标点替换、四种实时模式全部实测。远端整句只有 final。远端增量使用独立服务且只允许一个会话。未扩展实时辅助能力。 |

## 离线对照

沿用 [S3 装配](../s3-offline/README.md)和 [S1 音频](../s1-standard-gpu/samples.json)。各组均提交 `language=en`、`with_words=true`、`diarize=true`。每组另用短句明确关闭词时间和说话人，验证字段省略且无对应提示。

| 配置 | 短句 / 对话 / 长音频词数 | 有声样本说话人 | 有声样本提示 |
| --- | --- | --- | --- |
| standard | 6 / 18 / 180 | 有 | 无 |
| vllm | 6 / 18 / 180 | 短句、对话都有，长音频 28/30 段 | 长音频 `diarize` 一次 |
| remote-only | 0 / 0 / 0 | 无 | `with_words`、`diarize` |
| remote-align | 6 / 18 / 180 | 无 | `diarize` |
| remote-speaker | 0 / 0 / 0 | 有 | `with_words` |
| remote-all | 6 / 18 / 180 | 有 | 无 |

- standard 同时请求 `with_punc=true`。短句、对话、静音、88.65 秒长音频的 Python 直调、Python 任务、HTTP 同步、HTTP 任务结果逐字段相等，共 16 份。对比 [S5 对照结果](../s5-offline/async-20907e2.json)，唯一差异是已有原生标点或没有语音时去掉了 `with_punc` 误报。任务编号等外层字段不参与比较。
- 以 standard 的 OpenAI 兼容接口作为真实上游，另起 CPU 网关，开启 `--remote-word-timestamps`，不加载本地对齐器。短句的完整 `verbose_json` 与[入库样例](verbose.json)逐字段一致。对话返回 English、3 段各 6 个有效词。关闭 `with_words` 后 3 段均无词时间，正文相同。
- 向仅返回文本的 PocketSphinx 提交对话，网关启用独立对齐器。无语种提示、指定 `en`、指定 `en` 同时关闭 `with_words` 三次请求各转写 3 块，对齐调用数分别为 0、3、0。仅第一组提示 `with_words`，第二组每段 6 个有效词，第三组无词字段。三组全文相同，装配声明未变。
- [PocketSphinx 纯文本和本地补齐](../s4-second-model/responses.json)的 7 个顶层字段逐项相等。用同一段对话依次替换组件，每组均调用一次 VAD。Qwen + FSMN、PocketSphinx + FSMN、PocketSphinx + 能量 VAD、最后关闭恢复模型，ASR / 标点恢复调用数依次为 3/0、3/3、2/2、2/0。最后一组保留正文并提示 `with_punc`。
- 用同一次 vLLM 转写的全文和词时间分别调用 S5、S6 的 `_segment`。识别英文句号后，长音频从 24 段变为 30 段，噪声样本从 2 段变为 1 段。全文、词及词的起止时间均相同。分句对照使用独立的推理请求，与离线矩阵分开记录。纯静音和噪声上 vLLM 仍可能生成文字，重复识别的词数也可能变化。standard 和四种远端组合对此均返回空段且无提示。双音色对话在 standard 下仍只得到一个说话人标签。本次不以识别准确率或分离质量作为通过依据。

### 说话人标签的逐句复核

`offline.py` 从原始音频重新计算能量 VAD 区间，逐句检查缺失标签是否与无重叠区间一致。vLLM 长音频第 16 句的词时间在 43.767–44.727 秒，落在前段结束 43.68 秒和后段开始 45.03 秒之间。第 30 句的起止时间均为 75.92 秒。两句都没有可投票的窗口，保留正文和词时间，不填标签。第 16 句有时长，因此返回一次 `diarize`。这次结果不改变全局能力。

复测中纯静音曾返回 4 段 13 个词，其中两段时长为零，原先会误报 `diarize`。修复后零时长句单独缺少标签不触发提示，整次分离无产出仍提示。standard 和远端离线流程在分句后重新投票，避免沿用整块的说话人。回归用例分别覆盖[零时长](../../../asr-service/tests/unit/runtime/test_vllm_offline.py)和[同一块内两段语音之间的空隙](../../../asr-service/tests/unit/pipeline/test_remote_offline.py)。

同一份长音频在两次服务进程中分别得到 3 和 4 个说话人簇。为区分模型波动和编排差异，固定 CAM++ 输出的 50 个 192 维向量和最终句子，分别用 S5 和 S6 的离线流程回放。两版的[聚类代码](../../../asr-service/app/runtime/speaker_cluster.py)相同。每版各回放 40 次，按 2、3、4 个簇统计，S5 分别出现 2、30、8 次，S6 分别出现 6、25、9 次。所有回放均只缺第 16 和第 30 句的标签。再给两版输入相同的聚类分配，24 次逐句及总表对照完全相等。聚类数量的波动和前述双音色漏分留给 S7 质量评测。

### 主转写失败

在 CPU 远端网关开启鉴权、两种兼容协议和流式接口，使用 [PocketSphinx 英文上游](../s4-second-model/upstream.py)。提交短句，语种指定 `zh`，上游拒绝并返回 HTTP 400。DashScope 文件使用本地回环 URL，仅测试网关放行私网下载。

- 原生同步 HTTP 返回 502，异步任务进入 `failed`。OpenAI 返回 HTTP 500 和 `internal_error`，DashScope 任务进入 `FAILED`，子项为 `InternalError`。后面三者保留上游 HTTP 400 状态。改回 `en` 后同步请求得到 200 和非空正文。
- 原生 WS 收到致命 `internal` 错误和 `session.closed`，OpenAI 收到 `server_error`，DashScope 收到 `task-failed`。三个会话均未发 final。全部七个入口均未返回上游地址、错误原文、凭据或内部调用栈。

## 实时对照

| 模式 | 沿用场景，每种运行三种协议 | 通过 | final 总数 |
| --- | --- | ---: | ---: |
| standard | 两句、尾句冲刷、断连恢复 | 9/9 | 12 |
| 远端整句 | 前三项、慢响应、慢响应期间断连恢复 | 15/15 | 21 |
| 本地 vLLM | 两句含尾句、慢输入、收到 partial 后断连、重连 | 12/12 | 18 |
| 远端增量 | 同本地 vLLM | 12/12 | 18 |

按协议和场景对照 [S4 整句](../s4-realtime/results.json)、[慢响应断连](../s4-realtime/cancel.json)及[增量事件](../s4-upstream/gateway.json)。共收到 69 个 final，各场景的编号与顺序均一致。整句无 partial，增量每个完整句在送完尾音前都有非空 partial。主动中断用例仅接收 partial 后断开，重连后两句均完整。无新增丢句、重复 final 或跨会话残留。远端增量的开关、连续提交及实时矩阵合计向独立服务发出 25 次 start、825 次 chunk 和 25 次 finish。出现过 chunk 的 25 个会话 ID 各结束一次，全部请求均返回 200。

- 远端整句的慢响应断连场景中，原生和 DashScope 在 2 ms 后重新握手，OpenAI 首次收到 403，重试后共用 106 ms。三个旧请求的代理响应分别在断连后 1,253、1,253 和 1,257 ms 释放。限一个会话的配置下，占用中第二个连接收到 HTTP 403。刚断开的连接也可能短暂占用名额，重连脚本遇 403 后每 100 ms 重试，最长等待 5 秒。
- 单独在同一 OpenAI 连接连续提交两句，句间不补静音。原生 vLLM 修复前第二次提交超时。修复后四种模式都只收到 `item_0`、`item_1` 各一次。实测覆盖的是语句对应关系和资源释放，非吞吐或延迟门槛。
- standard 开启鉴权及两种兼容协议，在回环端口运行 `scripts/e2e/compat_e2e.py` 和 `v2.4.2` 的原版脚本，分别通过 11/11 和 9/9。该实例为本地 DashScope 文件下载开启 `--compat-fetch-allow-private`。

## 复现

此处复现 S6 的 `83fcde6861c5b816b0a30bcc2805760a42d48312`。脚本保留 S7 调整聚类前的说话人预期。请按[历史复现步骤](../README.md#历史复现)准备同版本服务与客户端。验证新代码请用[当前分支回归](../README.md#当前分支回归)。

从 `asr-service/` 执行。客户端使用 Python 3.12、websockets 16、httpx 和支持 flite 的 FFmpeg。准备好 S1 权重，启动对应的服务后逐组运行。下面的端口仅绑定回环地址。

```sh
export PYTHONPATH=. HF_HUB_OFFLINE=1
B=../docs/baselines
S="$B/s6-capabilities"
D=$(mktemp -d)
venv/bin/python "$B/s1-standard-gpu/samples.py" "$D/samples" > "$D/samples.json"
venv/bin/python "$S/vad.py" "$D/samples/dialogue.wav" "$D/vad.json"
```

`app.main` 共用 `--host 127.0.0.1 --port 18785 --no-web --enable-stream --enable-openai-api --enable-dashscope-api`。同一时刻只运行一种网关。若网关开启鉴权，客户端按相同值设置 `ASR_API_KEY`。增量脚本与连续提交脚本在无鉴权的隔离回环服务运行。

| 配置 | 环境与附加参数 |
| --- | --- |
| standard | `venv`，`--config ../docs/baselines/s1-standard-gpu/config.yaml`。四入口对照时另启用独立任务库。 |
| vllm | `venv-vllm`，S1 配置加 `--serve-mode vllm --gpu-memory-utilization 0.50 --vllm-max-model-len 4096 --vllm-chunk-size-sec 0.5 --max-stream-sessions 1` |
| remote 系列 | `venv`，`--config ../docs/baselines/s2-remote/config.yaml --remote-base-url http://127.0.0.1:18767/v1 --max-stream-sessions 1`，按 [S3 表](../s3-offline/README.md)追加各组开关。使用 [S2 上游](../s2-qwen-http/README.md)和 [S4 延迟代理](../s4-realtime/README.md)，固定 18764 / 18767。 |
| incremental | `venv`，`--no-config --device cpu --serve-mode remote --remote-base-url http://127.0.0.1:18841/v1 --remote-model pocketsphinx-en-us --remote-stream-url http://127.0.0.1:18842 --no-speaker --max-stream-sessions 1`。18841 运行 [PocketSphinx](../s4-second-model/README.md)，18842 运行 [Qwen 增量服务](../s4-upstream/README.md)。 |

```sh
# NAME 分别取六种离线配置名。incremental 仅运行 session.py 和下方的增量检查。
NAME=standard
venv/bin/python "$S/offline.py" "$NAME" "$D/samples" "$D/$NAME.json"
venv/bin/python "$S/session.py" "$D/samples/short.wav" "$D/$NAME-session.json"
WS=ws://127.0.0.1:18785
venv/bin/python "$B/s4-realtime/matrix.py" --mode standard --base "$WS" --out "$D/standard-ws.json"

# 远端整句。网关启动前先运行 node "$B/s4-realtime/slow-proxy.mjs" "$D/delay" > "$D/proxy.log"
venv/bin/python "$B/s4-realtime/matrix.py" --base "$WS" --slow-base "$WS" \
  --marker "$D/delay" --proxy-log "$D/proxy.log" --out "$D/remote-normal-ws.json"
venv/bin/python "$B/s4-realtime/matrix.py" --base "$WS" --slow-base "$WS" \
  --marker "$D/delay" --proxy-log "$D/proxy.log" --cancel-only --out "$D/remote-cancel-ws.json"

# 同时运行 18764 和 18841 的上游时检查组件调用。
venv/bin/python "$S/components.py" "$D/samples/dialogue.wav" "$D/components.json"

# 在 vllm、incremental 各跑一遍。四种实时模式分别运行连续提交检查。
venv/bin/python "$B/s4-upstream/streaming.py" --base "$WS" --out "$D/$NAME-ws.json"
venv/bin/python "$S/commits.py"
```
