# S7 实时验收复现

当前脚本按能力声明选择后端，支持 standard 和远端整句的 `sentence`，以及 vLLM 和远端增量的 `incremental`。默认覆盖原生 v2、OpenAI、Paraformer 和 Qwen 四种协议。Qwen 的预览按 `text + stash` 核对。已归档的历史数据仅覆盖前三种协议。

复现历史部署时使用独占的 CPU 网关，启用原生、OpenAI、DashScope 实时端点，限制为一个会话。整句接文件转写上游，增量另配独立的 [Qwen streaming demo](../s4-upstream/README.md)。两种配置都保持实时词时间和说话人关闭。运行前记录镜像、提交、上游版本、进程重启时间和网络路径，切勿对共享实例做积压实验。

从仓库根目录运行。客户端需要 Python 3.11+、websockets 15 或 16、NumPy 和支持 flite 的 FFmpeg。不要用 `python -O`。网关启用鉴权时通过环境变量 `ASR_API_KEY` 提供密钥，HTTP 和 WebSocket 均使用 Authorization Bearer 请求头。

```sh
P=docs/baselines/s7-acceptance/realtime.py
D=$(mktemp -d)
python "$P" prepare --audio-dir "$D/pcm"
WS=ws://127.0.0.1:18785
WHERE=local
KIND=sentence
```

在一台机器生成四份 16 kHz、单声道、小端 int16 PCM，跨机复用整个 `pcm` 目录。脚本记录时长和 SHA-256。传入 `--audio-dir` 后客户端无需 FFmpeg。整句用 [S4 短句](../s4-realtime/matrix.py)，增量用 [S4 长句](../s4-upstream/streaming.py)，两类样本的延迟分开报告。

## 这次测试的部署方式

沿用[文件验收环境](reproduce.md)的 CPU 镜像、Compose 挂载和两个独立密钥，启动时指定 `MODEL_SOURCE=manual`。以 [remote 示例](../../../asr-service/config.remote.example.yaml) 为基础，保持实时打开，关闭远端对齐及说话人，另设 `max_stream_sessions: 1`、`enable_openai_api: true` 和 `enable_dashscope_api: true`。每次冷启都完整重启上游 Qwen 进程并强制重建网关容器，保留机器的文件和编译缓存。只探测文件服务 `/v1/models` 或 demo 首页和网关健康状态。PID、上游启动及就绪时间、容器启动时间和镜像 ID 在两份结果的 `boots` 中。

| 标记 | 客户端和 CPU 容器 | 上游与网络 |
|---|---|---|
| local | Linux amd64，网关回环 18785 | 同机 RTX 3090，上游绑定 docker0 的 172.17.0.1 |
| cross | macOS，Docker Desktop 的 Linux arm64 容器，回环 18786 | 同一 Linux 测试机的 RTX 3090，通过 SSH 本地转发跨主机连接 |

两个实验中客户端与网关均同机。跨机改变了网关硬件及上游路径，不能从两组数据推算纯网络开销。跨机先在 Mac 上把远端的文件服务、备用离线服务和 demo 转发到回环，`SSH_TARGET` 为获授权的测试机。准备好同一批 PCM 后把 `WS` 的端口改为 18786，`WHERE=cross`。

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:28764:172.17.0.1:18764 \
  -L 127.0.0.1:28841:172.17.0.1:18841 \
  -L 127.0.0.1:28842:172.17.0.1:18842 "$SSH_TARGET"
```

**整句**沿用 [S2 文件服务](../s2-qwen-http/README.md)，上游监听 172.17.0.1:18764。用下列代理转发所有请求。仅有标记文件时在收到 POST 响应头后延迟两秒。Linux 同机使用 `ASR_REMOTE_BASE_URL=http://host.docker.internal:18767/v1`，Mac 跨机用 `http://host.docker.internal:28769/v1`。启动网关前在另一个终端按位置选择一份代理，使用与探针相同的 `D`。

```bash
proxy=docs/baselines/s4-realtime/slow-proxy.mjs
if [ "$WHERE" = local ]; then
    sed 's/127\.0\.0\.1/172.17.0.1/g' "$proxy" >"$D/slow-proxy.mjs"
else
    sed 's/18764/28764/g;s/18767/28769/g' "$proxy" >"$D/slow-proxy.mjs"
fi
node "$D/slow-proxy.mjs" "$D/delay" >"$D/proxy.log"
```

**增量**先停文件版 Qwen，释放显存。在测试机分别启动 [S4 的 PocketSphinx 离线服务](../s4-second-model/README.md) 和独占的 Qwen demo。前者只供离线路由及模型发现。两者都限隔离网络。独立 demo 用 `qwen-asr 0.0.6`、`vLLM 0.14.0` 和同一份 1.7B 权重。

```bash
# 在两个终端分别运行。第二个终端使用 vLLM 环境。
python -m uvicorn upstream:app --app-dir docs/baselines/s4-second-model \
  --host 172.17.0.1 --port 18841
qwen-asr-demo-streaming --asr-model-path "$MODELS/asr/1.7b" \
  --host 172.17.0.1 --port 18842 --chunk-size-sec 0.5 --gpu-memory-utilization 0.68
```

上游不使用文件版密钥，网关启动前执行 `unset ASR_REMOTE_API_KEY`，仍保留客户端的 `ASR_API_KEY`。设置 `remote_model: pocketsphinx-en-us`，`ASR_REMOTE_BASE_URL=http://host.docker.internal:18841/v1`，`remote_stream_url: http://host.docker.internal:18842`。跨机时端口依次改为 28841、28842。验证 `stream.backend` 分别为 `vad-offline` 和 `remote-qwen-streaming`。同一时刻只运行一组，关闭另一组的网关或保持空闲。

## 冷启动与预热

分别设置 `KIND=sentence` 和 `KIND=incremental`，切换到对应网关。网关和推理服务同机用 `WHERE=local`，跨主机用 `WHERE=cross`。`--location` 和 `--state` 为实验者标注。

每次完整重启对应推理服务，等就绪后直接测一个协议，不提前发有声请求。分别将 `PROTO` 改为 `native`、`openai`、`dashscope` 和 `qwen`，每次换协议或位置前重新冷启。

```sh
PROTO=native
python "$P" "$KIND" --base "$WS" --location "$WHERE" --state cold \
  --audio-dir "$D/pcm" --protocol "$PROTO" --out "$D/$KIND-$WHERE-cold-$PROTO.json"
```

模型完成一次有声推理后，不重启，运行预热矩阵。整句包含连续两句、单句不补静音立即结束、断连后重连冲刷。增量包含两句含尾句冲刷、慢输入、收到 partial 后断连、重新接入转写两句。

```sh
python "$P" "$KIND" --base "$WS" --location "$WHERE" --state warm \
  --audio-dir "$D/pcm" --out "$D/$KIND-$WHERE-warm.json"
python "$P" auxiliary --base "$WS" --location "$WHERE" \
  --audio-dir "$D/pcm" --out "$D/$KIND-$WHERE-auxiliary.json"
```

原生 `auxiliary` 沿用 [S6 的能力检查](../s6-capabilities/session.py)，同时请求 `with_words` 和 `diarize`。应只收到一条非致命 `params_ignored`，逐项说明被忽略的参数，最终正文有效且无词时间或说话人。占用唯一槽位时另一次同凭据握手须返回 HTTP 403。

## 整句慢响应与增量积压

整句预热矩阵可直接换成下列命令，额外覆盖两句上游各延迟 2 秒及等待慢响应时断连重接。使用上文的代理和网关配置。代理与客户端需共用标记文件、日志及可比较的系统时钟。另启慢响应网关时加 `--slow-base ws://主机:端口`。未提供代理参数的矩阵不含慢上游。

```sh
python "$P" sentence --base "$WS" --location "$WHERE" --audio-dir "$D/pcm" \
  --marker "$D/delay" --proxy-log "$D/proxy.log" --out "$D/sentence-$WHERE-warm-slow.json"
```

增量预热后，在独占网关运行原生积压实验。发送首秒语音，紧接着突发略超 `session.created.limits.max_backlog_bytes` 的静音，每帧最多 64 KiB。要求并发握手被拒、收到致命 `backlog_overflow` 和 `session.closed`，随后重新连接并按正常速率转写两句。此项验证应用层保护和恢复，不测吞吐。

```sh
python "$P" pressure --base "$WS" --location "$WHERE" \
  --audio-dir "$D/pcm" --out "$D/incremental-$WHERE-pressure.json"
```

## 判读

- 每次会话写入 `sessions`，按协议、用例和语句顺序读取。任一项失败退出码为 1，后续用例继续。冷启首句未达标时 S4 探针收到首个 final 即判失败，未发送的第二句不计丢句。冷、热结果分别列出。
- 失败时记录异常类、固定类别和握手 HTTP 状态码（如有），不保存异常原文、握手响应头或错误正文。已验证的原生提示只保留错误码、致命标志及被忽略的参数名。消息结构校验失败时只保留事件时序。
- `partial_minus_end_ms` 为每句首条非空 partial 或 delta 到达时刻减去该句送完的时刻，负值表示提前。还须满足收到时已发送的音频量小于该句尾帧送完时的累计量。整句为 `null`，即不适用。`end_to_final_ms` 从语句音频结束计至 final，包含等待 VAD 的时间。
- `revisions` 按相邻非空累计文本统计后一次未以前一次为前缀的次数，包含标点替换。OpenAI 只发追加 delta，修订次数记为 `null`，以 completed 全文为准。
- 按句序将每条 final 与对应句末配对。负延迟原样记录，提前返回或缺少延迟数据均判失败。`expected_finals`、`final_ids`、`missing_finals`、`duplicate_finals` 配合关键词和顺序核对。OpenAI 在提交结束后继续观察 500 ms。
- 主动中断增量会话前必须已收到非空 partial 或 delta，原连接无需 final。恢复会话须通过完整两句判据。`reconnect_ms` 与 `handshake_403_count` 记录断连到重新握手及拒绝次数。

## 不启动模型查看本轮记录

在仓库根目录运行。每行依次列出位置和状态所在的批次、协议、场景、是否达标、增量偏移、final 延迟、缺失、重复及失败原因。负的增量偏移表示首条增量在句末前到达。辅助提示和积压拒绝另看对应的 `events`。

```bash
python - <<'PY'
import json
from pathlib import Path

base = Path("docs/baselines/s7-acceptance")
for kind in ("sentence", "incremental"):
    runs = json.loads((base / f"{kind}.json").read_text())["runs"]
    for name, run in runs.items():
        for row in run["sessions"]:
            print(name, row["protocol"], row["case"], row["passed"],
                  row.get("partial_minus_end_ms"), row["end_to_final_ms"],
                  row.get("missing_finals"), row.get("duplicate_finals"), row.get("error", ""))
PY
```
