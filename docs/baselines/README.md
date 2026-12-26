# 本地后端跨阶段回归

[S5](s5-offline/README.md) 固定了四种入口的结果，[S6](s6-capabilities/README.md) 去掉已有原生标点或静音时的 `with_punc` 误报，[S7](s7-acceptance/README.md) 修正了说话人聚类。旧脚本仍按各自版本断言。检查新版本用 [regression.py](regression.py)，复现当时的记录用[历史提交](#历史复现)。

## 当前分支回归

在装好 standard 和 vLLM 两套环境的 Linux GPU 测试机上，从仓库根目录用 Bash 运行。需要 S1 的五份权重、支持 flite 的 FFmpeg 和 [S7 中文样本来源](s7-acceptance/criteria.md)。使用独占的 18785 回环端口，串行启动各组服务。standard 正常组还会在客户端加载一份模型。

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
- 其他五组对七份有声样本关闭词时间，启用说话人分离。另用英文短句显式请求词时间，完整组必须返回合法词条，故障组必须保留正文与标签，仅提示一次 `with_words`。纯静音和纯噪声只在 standard 完整组验收，vLLM 在这两项上的既有限制见 [S6 离线对照](s6-capabilities/README.md#离线对照)。
- 每次先重算 [S7 归档指标](s7-acceptance/metrics.json)，再按[原判据](s7-acceptance/criteria.md)逐样本对照 S7 候选。错误字词、错轮、缺轮、漏切、误切均不得增加，已知双人不能合成一人。分段时间合法、全文与分段对应。应无词时间时连空的 `words` 字段也不能出现。

### 3090 验证记录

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
