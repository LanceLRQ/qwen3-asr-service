# 本地后端跨阶段回归

[S5](s5-offline/README.md) 固定了四种入口的结果，[S6](s6-capabilities/README.md) 去掉已有原生标点或静音时的 `with_punc` 误报，[S7](s7-acceptance/README.md) 修正了说话人聚类。旧脚本仍按各自版本断言。检查新版本用 [regression.py](regression.py)，复现当时的记录用[历史提交](#历史复现)。

## 当前分支回归

在装好 standard 和 vLLM 两套环境的 Linux GPU 测试机上，从仓库根目录用 Bash 运行。vLLM 环境须按 [requirements-vllm.txt](../../asr-service/requirements-vllm.txt) 安装随包提供检测权重的 `silero-vad`。需要 S1 的五份权重、支持 flite 的 FFmpeg 和 [S7 中文样本来源](s7-acceptance/criteria.md)。使用独占的 18785 回环端口，串行启动各组服务。standard 正常组还会在客户端加载一份模型。

```bash
set -euo pipefail
umask 077
P="$PWD/asr-service"
B="$PWD/docs/baselines"
PY="$P/venv/bin/python"
D=$(mktemp -d)
echo "测试目录 $D"
export MODEL_SOURCE=manual HF_HUB_OFFLINE=1 NO_PROXY=127.0.0.1,localhost
export GATEWAY=http://127.0.0.1:18785 PYTHONPATH=.
export ASR_API_KEY="$("$PY" -c 'import secrets; print(secrets.token_hex(24))')"
cd "$P"
sha256sum -c "$B/s1-standard-gpu/weights.sha256"
"$PY" "$B/s1-standard-gpu/samples.py" "$D/samples" > "$D/s1.json"
cmp "$D/s1.json" "$B/s1-standard-gpu/samples.json"
"$PY" "$B/s7-acceptance/samples.py" "$D/samples" "$P/models/speaker/campplus/examples" > "$D/samples.json"
cmp "$D/samples.json" "$B/s7-acceptance/samples.json"
```

在同一终端继续执行。故障组只复制应用和必要的配置，原始模型目录保持不变。`missing` 使用空目录，`partial` 仅保留对齐器配置和词表。`--missing-aligner` 仅指定客户端的预期，服务端仍请求加载对齐器。

```bash
for name in standard-good vllm-good standard-missing standard-partial vllm-missing vllm-partial; do
  mode=${name%-*}
  state=${name#*-}
  cd "$P"
  client=()
  if [[ "$state" != good ]]; then
    run="$D/$name/asr-service"
    mkdir -p "$run/models/align/0.6b"
    cp -a app "$run/"
    ln -s "$P/models/"{asr,vad,speaker} "$run/models/"
    if [[ "$state" == partial ]]; then
      cp "$P/models/align/0.6b/"*.{json,txt} "$run/models/align/0.6b/"
    fi
    cd "$run"
    client+=(--missing-aligner)
  fi
  server="$PY"
  args=(--config "$B/s1-standard-gpu/config.yaml" --host 127.0.0.1 --port 18785 --no-web
        --api-key "$ASR_API_KEY" --enable-stream --enable-openai-api --enable-dashscope-api
        --enable-task-store --task-db-path "$D/$name.db")
  if [[ "$mode" == vllm ]]; then
    server="$P/venv-vllm/bin/python"
    args+=(--serve-mode vllm --gpu-memory-utilization 0.50 --vllm-max-model-len 4096
           --vllm-chunk-size-sec 0.5 --max-stream-sessions 1)
  fi
  test -z "$(ss -H -lnt 'sport = :18785')"
  "$server" -m app.main "${args[@]}" > "$D/$name.log" 2>&1 &
  pid=$!
  trap 'kill -TERM "$pid" 2>/dev/null || true' EXIT
  for i in {1..180}; do
    curl -fs "$GATEWAY/v2/health" -o /dev/null && break
    kill -0 "$pid"
    sleep 1
  done
  curl -fsS "$GATEWAY/v2/health" -o /dev/null
  "$PY" "$B/regression.py" "$mode" "$D/samples" "$D/$name.json" "${client[@]}"
  "$PY" "$B/s6-capabilities/session.py" "$D/samples/short.wav" "$D/$name-ws.json"
  if [[ "$state" != good ]]; then grep -q '本地对齐器加载失败' "$D/$name.log"; fi
  kill -TERM "$pid"
  wait "$pid" || true
  trap - EXIT
done
cd "$P"
```

每组的离线指标、实时结果和日志保存在 `$D`。检查结束后可删除该临时目录。只测已启动的服务时，按上面的配置准备样本和鉴权，单独运行 `regression.py`。不要使用 Python 的 `-O` 选项。

### 验收标准

- 每组核对健康检查、能力查询、实时握手和实际输出。HTTP 同步不新增任务，异步只新增一个，两个入口的转写结果逐字段相等，源音频摘要保持不变。另用双人录音同时关闭词时间和说话人，确认仍有正文，且不返回词、标签或告警。
- standard 完整组对九份样本加跑 Python 直调和 Python 任务。对 [S5 四份结果](s5-offline/async-20907e2.json)逐字段比较，只接受去掉上述误报和按 S7 参考轮次修正段标签与说话人列表。正文、段数、时间和词条仍须完全一致。
- vLLM 完整组对全部七份有声样本启用说话人分离，分别开启和关闭词时间。分段原文拼接须与全文逐字符一致，开启时每段必须有合法词条。四组权重故障对同七份样本关闭词时间，另用英文短句显式开启，必须保留正文与标签，仅提示一次 `with_words`。
- 六组均用指定英语的纯静音和纯噪声检查空结果。standard 完整组开启词时间，其他五组分别开关词时间。要求全文为空字符串、分段为空列表，无词条、说话人或缺项提示。vLLM 离线和实时的能力声明均需反映人声检测和已装配的能量 VAD。
- 每次先重算 [S7 归档指标](s7-acceptance/metrics.json)，再按[原判据](s7-acceptance/criteria.md)逐样本对照 S7 候选。错误字词、错轮、缺轮、漏切、误切均不得增加，已知双人不能合成一人。分段时间合法、全文与分段对应。应无词时间时连空的 `words` 字段也不能出现。

### 3090 验证记录

#### vLLM 纯静音与噪声

2026-12-26，以 `6a7e000` 为修复前对照。S1 的 5 秒静音和白噪声在指定英语、开启词时间和说话人分离时，分别产生 4 段 13 词和 1 段 2 词。实时白噪声还产生了 7 次中间结果和 1 次最终结果。自动判断语种时，两份离线样本原本就没有正文。

本次在 RTX 3090 上使用同一组权重。Silero 在 CPU 上检查 16 kHz 单声道音频，连续两个 32 ms 帧的语音概率都达到 0.5 即放行。整块保留原始音频，实时只在起句时检查。原生 WS 按 20 ms 和 100 ms 推流，静音、白噪声、高斯噪声、低音量高斯噪声、两端补静音的噪声、响度突变的噪声、粉红噪声、低通噪声、50 Hz 嗡声和直流偏置均未产生中间或最终文字。两种包长下的英文短句、短词、带噪英文和两份带噪中文均有最终文字。

离线上述十份无语音输入分别指定中文、英文和自动语种，30 次同步调用均无正文、分段、说话人或提示。英文短句、中文含噪样本、轻声英文和中文、短词、长静音夹短句、另加 6 dB 信噪比的英文与 3 dB 信噪比的中文共八份有声结果与修复前逐字段一致。极短发音、自然环境中的复杂噪声和音乐未做系统评测。

六组回归共 174 次离线调用，75 条 HTTP 异步任务全部完成。两份无语音样本覆盖其中 22 组同步与异步对照。四组对齐权重故障均只在启动时记录一次加载失败。四份双人样本共 57 轮，无错轮、缺轮、漏切或误切。中文对话和长音频仍各漏掉 2 个和 10 个「嗯」。

vLLM 完整组另对九份样本开启词时间与说话人分离。Python 直调、Python 任务、HTTP 同步和 HTTP 任务共 36 份结果按样本逐字段一致。长音频首块完成后取消，复用实例可继续转写。将 S1 噪声重复 34 次，再接 12 秒静音和 S1 英文短句，关闭说话人分离，保留词时间。首块跳过，进度仍从 10% 经 47.5%、85% 到达 100%。短句保留原文，6 个词的开始时间均在第 182 秒之后，首词为 183.24 秒。

另以 `--no-speaker --no-vllm-align` 启动 vLLM。两份无语音样本在中、英、自动语种和两项同时开关的 12 组请求中同步与异步一致。OpenAI 兼容 HTTP 的 JSON、详细 JSON、文本、SRT 和 VTT 均无转写文字。DashScope 实时没有生成转写事件。OpenAI 实时在同一连接依次提交噪声、静音和两次短句，仅收到两条短句的完成事件，编号为 `item_0`、`item_1`。

#### vLLM 同时开启词时间与说话人分离

2026-12-26，以 `e547d23` 为修复前对照，在同一台 RTX 3090 上复用上面的 S1 权重和 S7 样本。指定 `language=en` 或 `zh`、`with_words=true`、`diarize=true`。按 [S7 判据](s7-acceptance/criteria.md)逐轮核对，并要求四份双人样本的错轮、缺轮、漏切、误切全部为零。

| 样本 | 参考轮数 | 修复前错轮 / 缺轮 / 漏切 / 误切 | 修复后错轮 / 缺轮 / 漏切 / 误切 | 修复后段数 / 词条数 |
| --- | ---: | --- | --- | --- |
| 英文对话 | 3 | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 3 / 18 |
| 英文长音频 | 30 | 4 / 4 / 3 / 1 | 0 / 0 / 0 / 0 | 30 / 180 |
| 中文对话 | 4 | 1 / 0 / 2 / 0 | 0 / 0 / 0 / 0 | 4 / 80 |
| 中文长音频 | 20 | 5 / 0 / 10 / 0 | 0 / 0 / 0 / 0 | 20 / 400 |

缺轮也计入错轮。修复前英文长音频有两段无法投票，时间漂移还导致最后四轮没有对应标签。分轮对齐后，末词结束时间从 75.92 秒变为 87.51 秒。中文对话原来只返回三段，按四轮投票为 `ABBB`，修复后返回四段 `ABAB`。另传 `max_segment=5` 验证上述四份样本，轮次指标和词条数相同。

七份有声样本的词条数、归一化正文和字词错误均与修复前相同。两份中文双人样本的原生标点有变化，中文对话、长音频仍分别漏掉 2 个、10 个「嗯」。逐轮核对时各段时间都与对应语音区间重叠，词时间单调且在段内。没有逐词人工时间标注，未测绝对边界误差、自然会议和重叠语音。

逐轮调用增加了推理次数。一次同步请求对照中，英文长音频从 2.46 秒变为 2.96 秒，中文长音频从 3.82 秒变为 4.12 秒。该数据包含客户端开销，未控制并行测试的 CPU 负载，仅作单次观察。

扩展后的六组回归共 134 次离线调用，55 个 HTTP 异步任务全部完成，六组实时开关均与能力声明一致。vLLM 完整组在七份有声样本上开关词时间，全文逐字符一致。关闭说话人分离并保留词时间时，英文对话有词条，无说话人字段或提示。

另在 HTTP 服务退出后，用 `venv-vllm` 和相同服务参数调用 `open_offline`。七份有声样本同时开启词时间和说话人分离，Python 直调、Python 任务、HTTP 同步与 HTTP 任务的 28 份结果按样本逐字段相等。中文长音频第一块完成后取消，随后同一实例能继续识别短句。独立 Python 进程运行期间整卡显存每 250 ms 采样一次，最高 13,071 MiB，退出后回到 13 MiB。

当前兼容脚本在 standard、vLLM 上分别通过 11/11。v2.4.2 原版脚本在 standard 上通过 9/9，在 vLLM 上通过 8/9。唯一失败项 `dashscope-realtime` 要求每条消息都是整句，遇到增量消息即失败。用 `e547d23` 的 vLLM 服务单独复测该项，旧脚本同样失败，当前脚本通过。两版脚本的离线检查均通过。

#### 无词时间及对齐器故障的首次回归

2026-12-26，运行时代码 `e19ea689bb65d179669eef6a9031ee01ba84796a`，RTX 3090 24 GiB，沿用 [S6 两套环境](s6-capabilities/README.md)。六组共 122 次离线调用，含每组一次双项关闭。六个独立任务库共 49 条记录，全部完成。各组另测同一短句的实时开关，声明与实际结果一致。

| 后端与对齐权重 | 逐项核对结果 |
| --- | --- |
| standard 完整 | 九份样本、四个入口共 36 份结果一致。静音与纯噪声无正文。对 S5 的差异仅有上述两项。 |
| vLLM 完整 | 显式开启词时间的英文短句有 6 个词。关闭词时间时英文对话和长音频分别为 3、30 轮，中文分别为 4、20 轮。四份样本均无错轮、缺轮、漏切或误切。 |
| standard、vLLM 各两组故障 | 每次冷启动仅记录一次对齐器失败。主转写可用，词时间能力关闭，说话人能力保留。无词时间时的双人轮次与完整组一致。 |

另在四组故障服务各跑英文、中文双人样本，省略 `with_words` 和显式开启共 16 次。前者无告警，后者只提示一次 `with_words`，其他字段逐项相等。原版 S5 四份和 S6 五份 standard 样本的复现结果分别与归档相同。当前与 v2.4.2 兼容客户端分别通过 11/11 和 9/9。

standard 英文长音频仍有 5 处替换错误（180 个参考词）。两种后端的中文对话和长音频分别漏了 2/82 和 10/410 个字，漏字均为「嗯」。

另外抽查 vLLM **开启词时间**的原有分句路径，按 S7 时间重叠判据，中文对话和长音频分别漏切 2 次、10 次，英文长音频有 4 轮未匹配到标签。上表无词时间的结论不覆盖该路径，也不覆盖重叠语音或自然会议。

## 历史复现

服务端、客户端与脚本使用同一个提交。从仓库根目录执行以下命令，在临时工作树中按 [S5 复现步骤](s5-offline/README.md#复现)或 [S6 复现步骤](s6-capabilities/README.md#复现)运行。只复用已有的环境和权重。原始断言保留在对应版本中。

```bash
repo="$PWD"
scratch=$(mktemp -d)
rev=d7a7be7845755e9255954eeeaeca9f5f2f4da35e  # S5
# rev=83fcde6861c5b816b0a30bcc2805760a42d48312  # S6
git worktree add --detach "$scratch/src" "$rev"
cd "$scratch/src"
for path in models venv venv-vllm scripts/e2e/.venv; do
  if [[ -d "$repo/asr-service/$path" ]]; then
    ln -s "$repo/asr-service/$path" "asr-service/$path"
  fi
done
```

停服后回到原目录，执行 `git -C "$repo" worktree remove "$scratch/src"`。
