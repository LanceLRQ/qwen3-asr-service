# S7-02　vLLM-Ascend 联调

**待联调。** 目前缺少获授权的昇腾设备、真实服务和贡献者的协议样本。下列工具可在专用环境回放。其他硬件上的演练和模拟响应只能检验工具，不能作为昇腾通过的证据。

## 双方先确认

- [ ] 记录日期、芯片型号与数量、驱动、固件、CANN、Python、torch、torch-npu、vLLM、vLLM-Ascend 及模型版本。附脱敏启动命令、镜像摘要和模型别名。
- [ ] 由贡献者列出已开放的协议、路由、鉴权方式、音频格式、时长和大小限制，并提供一组脱敏请求、响应。仅有聊天接口时，现有文件适配器不兼容，停止文件回放，另行评估聊天适配范围。
- [ ] 确认测试端点、时间窗、样本外发及保存权限。未知模型、错误凭据和故障注入须另获许可。禁止对生产或共享服务进行这些操作。
- [ ] 记录 CPU 网关提交或镜像摘要、脱敏配置和网络路径，确认网关与直连指向同一服务、同一模型。网关启动时会校验模型别名，启动成功无法证明转写接口也会拒绝未知模型。

## 运行

在仓库根目录使用 Python 3.11+、httpx 和 websockets 15/16。准备两份经授权的中文 PCM16 WAV，均为 16 kHz 单声道。短样本用完整单句，长样本用多句且有明显停顿的语音，跨越多个 5 秒合并区间。长音频也会整份直传一次，先核对上游限制。保留双方约定的参考文本，用于人工核对内容。

在安全环境中分别注入上游地址 `ASR_REMOTE_BASE_URL`（含 `/v1`）、上游 Bearer 密钥 `ASR_REMOTE_API_KEY` 和网关 Bearer 密钥 `ASR_API_KEY`。地址使用 HTTPS 或已受保护的本地隧道。工具不读取配置文件。异步转写会产生一条网关任务，按约定处理任务与日志留存。

```sh
P=docs/baselines/s7-acceptance/ascend.py
G=http://127.0.0.1:18785
D=$(mktemp -d)
SHORT=/path/to/short.wav
LONG=/path/to/long.wav
```

网关尚未部署时可先单独勘验上游，无需网关密钥。仅在已获负例授权时保留 `--negative`。在同一轮中只对一条命令加此选项，避免重复发送负例。

```sh
python "$P" --authorized --direct-only --model qwen3-asr --short "$SHORT" \
  --negative --out "$D/protocol.json"
```

完整回放使用 [CPU 网关示例](../../../asr-service/config.remote.example.yaml) 的独立副本。按上游设置 `remote_model`，开启 `remote_enable_align`、`enable_speaker` 和 `enable_stream`，保持 `remote_word_timestamps` 关闭。准备 FSMN VAD、独立对齐器和 CAM++ 权重。确认启用整句后端 `vad-offline`。

```sh
python "$P" --authorized --gateway "$G" --model qwen3-asr \
  --short "$SHORT" --long "$LONG" --out "$D/replay.json"
```

## 证据判读

JSON 的 `checks` 逐项独立判断。退出码 0 表示本次所选检查都符合预期，1 表示至少一项不符，2 表示参数有误。未选择的检查没有证据。报告保留样本和正文 SHA-256、字数、状态及结构摘要，不写地址、密钥、文件名、原始正文或错误消息。每次使用不同输出路径。报告始终保留 `ascend: 待联调`，工具无法识别物理设备。

| 检查 | 应核对的证据 |
| --- | --- |
| `models` | `GET /v1/models` 的 `data[].id` 中包含指定别名。 |
| `direct_short_auto`、`direct_short_zh`、`direct_long_zh` | `POST /v1/audio/transcriptions` 使用 multipart 的 `model`、`file`，短句分别省略 `language` 和传 `zh`。要求 JSON 的 `text` 去除可选 Qwen 前缀后含汉字。长样本传 `zh`。 |
| `unknown_model`、`wrong_key` | 在省略语种的成功请求上分别只改模型为 `s7-nonexistent-model` 或密钥为固定无效测试值，每种仅发一次。期望前者为 400/404/422，后者为 401/403。HTTP 2xx 时检查是否实际返回转写及其摘要是否等于对照。若模型发现正常而转写忽略别名，单独记录该差异。 |
| `cpu_gateway`、`sync_short`、`async_long` | `/v2/health` 为就绪的 remote CPU 网关。短句走 `POST /v2/asr/sync`，长音频走 `POST /v2/asr`，轮询 `GET /v2/tasks/{task_id}` 至 completed。两者都要求非空分句和含汉字的全文。 |
| `multiple_chunks` | 当前 [远端离线流水线](../../../asr-service/app/pipeline/asr_pipeline.py) 在每块结束后上报进度。观察到严格介于 0.1 与 0.9 的进度才有多块证据。每 100 ms 轮询可能漏掉快速任务，缺失时用更长的多句样本重测，并核对专用实例的分块日志。输出句数经过重新分句，不能推算上游请求数。 |
| `local_alignment`、`local_speakers` | 直连中文响应仅提供文本，网关的词时间来源为独立对齐器、说话人来源为本地模型。核对两次离线结果的逐句词时间、文本覆盖、说话人标签和降级提示。 |
| `realtime_sentence` | 原生 `/v2/asr/stream` 按原速发送相同短句的 PCM。整句模式只应收到一条有效 final，无 partial 或错误，随后正常关闭。 |

`matches_direct_zh` 对比相同样本的直连正文与同步、异步或实时正文。VAD、分块、标点会影响摘要。差异本身不判协议失败，须人工核对参考文本，补记实际块数、边界、漏字、重复和标点变化。检测到汉字仅证明返回了中文字符，识别准确性仍需核对。

## 上游故障与恢复

先让专用网关通过启动检查。经授权后由环境负责人短时撤销这台网关的上游测试凭据，或隔离网关到测试上游的连接。保留客户端访问网关的有效凭据。按实际故障选一条命令。脚本只回放短句，不修改鉴权和网络，也不直连上游。

```sh
python "$P" --authorized --gateway "$G" --short "$SHORT" --failure auth --out "$D/auth.json"
python "$P" --authorized --gateway "$G" --short "$SHORT" --failure disconnect --out "$D/disconnect.json"
```

同步必须返回 502 和固定公开详情，异步必须为 failed、result 为空，公开错误应严格匹配上游 401/403 或连接失败、超时。恢复后再跑正常路径，保存恢复证据。

直连的 `passed` 仅判定文件协议和可解析中文。另查 `embedded_markers`，非零表示去掉第一个 Qwen 前缀后仍有内部标记，需单列直传和网关分块的差异。网关正文残留标记会判失败。`matches_direct_zh` 比较正文摘要，分块后的标点、语气词或语言标记都可能导致摘要不同。

双方将检查记录与版本清单、脱敏请求和响应、实际分块差异一同复核。协议一致时只补配置和证据。若模型发现、路径或响应结构不同，附最小请求、期望和实际结果，再评估 [远端适配器](../../../asr-service/app/engines/remote_asr_engine.py) 的最小调整。仅将实际联调的版本、协议和通过项写入结论，未执行或未核实的项目继续列为待联调。
