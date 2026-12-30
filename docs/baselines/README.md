# 离线转写跨阶段回归

[S5](s5-offline/README.md) 固定了四种入口的结果，[S6](s6-capabilities/README.md) 去掉已有原生标点或静音时的 `with_punc` 误报，[S7](s7-acceptance/README.md) 修正了说话人聚类。旧脚本仍按各自版本断言。检查新版本用 [regression.py](regression.py)，复现当时的记录用[历史提交](#历史复现)。

## 固定语料回归

第一次参与开发请先看[贡献指南](../../CONTRIBUTING.md#简体中文)或 [Contributing](../../CONTRIBUTING.md#english)。

日常跑 Quick，准备发版时跑 Benchmark。用同一组录音检查服务的转写、分段、时间戳及说话人输出，不给模型权重打分。接口一致性、故障注入及装配组合沿用下文的[工程回归](#当前分支回归)。

| 档位 | 转写录音 | 转写时长 | 覆盖 |
|---|---:|---:|---|
| Quick | 56 | 8 分 46 秒 | S7 九条工程样本、AISHELL-1 全部 20 位说话人、FLEURS 四种语言、英语会议和口音、4 组同句噪声对照 |
| Benchmark | 157 | 25 分 22 秒 | 含 Quick，扩至 12 组噪声对照，增加技术口述和 194.4 秒的中文四人会议 |

两档都复查 S7 的中英文换人顺序，发版档还列出四人会议的轮次和缺标签情况。专项请求单独计时，不改变转写服务的配置。

| 档位 | 分人和身份识别 | 声音事件和场景 | 缓存文件总数 |
|---|---|---|---:|
| Quick | CAM++ 无间隔换人 3 次，同人异录、异人各 1 次，共 5 次 | 狗叫、雨声、喷嚏、直升机、人声、静音，另用雨声关闭场景，共 7 次 | 63 |
| Benchmark | 含 Quick，复用 AISHELL-1 的 066、014、016 再做同人和异人对照，共 7 次 | 含 Quick，加婴儿哭声和链锯，共 9 次 | 166 |

三条换人用例都在 CAM++ 的 `1_a` 后直接拼接 `2_a` 的开头。服务开启分人和词时间时，向 `/v2/asr/sync` 只传音频和转写选项，检查两轮正文与说话人列表是否一致。`cam-joined` 保留第二人的前 3 秒。`cam-tail-short` 取前 0.75 秒检查末句漏分，`cam-tail-grid` 取前 1 秒检查末词越界。这两条短发言还要求词时间完整、与正文一致且未降级。

S7 的全零 PCM 必须无声音事件，场景时间线须全程为 `silence`。以上用例都复用缓存，不需要新下载。

在仓库根目录执行。GPU 脚本使用 `asr-service/venv`、本地 S1 权重和配置，在 `127.0.0.1:18785` 临时启动 standard 服务，结束时关闭本次进程。首次准备 S7 需要带 flite 的 FFmpeg。专项还需要本地 PANNs 16k 权重和对应运行依赖。

```bash
bash docs/baselines/corpus/gpu.sh             # 日常，默认 quick
bash docs/baselines/corpus/gpu.sh benchmark   # 仅发版前
bash docs/baselines/corpus/gpu.sh quick --baseline .cache/corpus/reports/历史报告.json
```

GPU 脚本通过 `--local-specials` 在测试进程里调用项目的真实 v2 路由。`/v2/speakers/identify` 对照内存中的匿名参照，不发登记请求，不读写业务声纹库，报告不含声纹向量。`/v2/audio/tag` 使用 PANNs 16k，独立于关闭打标的转写服务。任一专项加载失败都记为异常。

已有 v2 服务时也可直接运行客户端。省略 `--local-specials` 时，只向声明开启打标的服务发送事件请求，报告列出跳过的身份识别或事件专项。鉴权使用 `ASR_API_KEY`。下载遵循 `HTTPS_PROXY` 和 `HTTP_PROXY`，服务请求不走环境代理。

```bash
PY=asr-service/venv/bin/python
RUN=docs/baselines/corpus/run.py
"$PY" "$RUN" quick --prepare-only
"$PY" "$RUN" quick --url http://127.0.0.1:8765
"$PY" -B -m unittest discover -s docs/baselines/corpus -v
```

- [清单](corpus/samples.json)固定来源、版本、行号、ID 和 WAV 摘要。首次自动下载缺失录音，S7 沿用原生成器并优先读取本地 CAM++ 示例。MultiTalk 取四人各自的左声道等权混音。缓存位于 `.cache/corpus/audio/`，下次只补缺失或损坏项。上游版本或内容改变时先核对清单。音频和报告不提交。
- 环境声取自 Karol J. Piczak 的 [ESC-10 子集](https://github.com/karolpiczak/ESC-50/tree/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6)，保留原始 WAV 和逐条作者信息，见[来源与署名](https://github.com/karolpiczak/ESC-50/blob/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6/LICENSE)及 [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)。
- 预热一次，逐条请求 `/v2/asr/sync`。显式传语种和 `max_segment=5`，按服务声明开启词时间与分人。RTF 为正式请求总秒数除以音频总秒数。首次下载、启动、预热单独看，不计入 RTF。
- `.cache/corpus/reports/` 每次生成 Markdown 明细和 JSON 原始响应。默认对比同档、同清单和相同后端能力下最早通过的记录。首次开启词时间与分人时，另对照 S7 归档的九条输出，不跨环境比较速度。用 `--baseline 历史报告.json` 指定兼容的通过记录。`--work-dir` 可切换缓存和报告根目录。
- 专项在上述通过记录中另按清单、引擎和配置找基线，优先取首份覆盖全部专项的记录。旧报告可对比共有项，首次出现的用例标为新增。命中关系、事件与场景的标签或时间变化供复查。拒识时泄露身份、事件时间越界、置信度非法、场景覆盖不连续、关闭场景后事件改变均计为异常。不同事件允许重叠。
- 正文差异、分段和词时间变化、已声明的功能降级供复查。请求失败、有声空结果、静音出字、时间越界、部分识别失败及 S7 双人合并等计为异常。客户端退出码 0 表示完整性通过，1 表示发现异常，2 表示准备或运行条件不满足。失败记录不进入自动基线。

### 复测真实 vLLM

`gpu.sh` 只启动 standard。比较两个后端时，等脚本退出后再启动 vLLM。以下为 RTX 3090 24 GiB 的一组复测条件，使用同一份 [S1 配置](s1-standard-gpu/config.yaml)、1.7B、CUDA、词时间、分人和 5 秒最大分段。服务端使用安装了 [vLLM 依赖](../../asr-service/requirements-vllm.txt)的 `venv-vllm`，客户端使用装有测试依赖的 standard `venv`。两个终端从仓库根目录开始，预先设置同一临时 `ASR_API_KEY`。请使用空闲的回环端口。

For a real vLLM comparison, finish the standard run first. The example uses an RTX 3090 with 24 GiB, S1, 1.7B, CUDA alignment, diarization and a five-second segment limit. From the repository root, set the same temporary `ASR_API_KEY` in both terminals. Run the server in `venv-vllm` on an unused loopback port. Run the client in the standard `venv` with test dependencies.

**终端 1 · Server**

```bash
cd asr-service
MODEL_SOURCE=manual HF_HUB_OFFLINE=1 venv-vllm/bin/python -m app.main \
  --config ../docs/baselines/s1-standard-gpu/config.yaml \
  --host 127.0.0.1 --port 18785 --no-web --api-key "${ASR_API_KEY:?Set a temporary test key}" \
  --serve-mode vllm --gpu-memory-utilization 0.50 --vllm-max-model-len 4096 \
  --vllm-chunk-size-sec 0.5 --max-stream-sessions 1 \
  --vllm-enable-align --vllm-align-device cuda
```

**终端 2 · Client**

```bash
curl --noproxy '*' -fsS http://127.0.0.1:18785/v2/health
# Wait for status=ready, mode=vllm and device=cuda before starting.
MODEL_SOURCE=manual HF_HUB_OFFLINE=1 asr-service/venv/bin/python \
  docs/baselines/corpus/run.py benchmark --url http://127.0.0.1:18785 --local-specials
```

确认健康检查返回 `ready`、`vllm`、`cuda` 后再运行客户端。日常把 `benchmark` 换成 `quick`。指定历史报告时，追加 `--baseline` 和同一后端、同档位的 JSON 路径。客户端结束后在终端 1 按 Ctrl+C。比较耗时时保持机器、权重、依赖和负载一致，记录代码版本和启动参数。一次运行无法排除机器负载波动。

Use `quick` for daily checks. To pin the comparison, append `--baseline` and the path to a passing JSON report for this backend and profile. Stop the server with Ctrl+C in terminal 1. Record the revision, flags, weights and runtime versions. Compare timings under similar load on the same machine.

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

远端组按 [S7 的部署步骤](s7-acceptance/reproduce.md)从待测版本构建 CPU 镜像，连接独立的 Qwen 文件服务，开启本地对齐和说话人分离。网关就绪后，在同样设置了 `GATEWAY`、`ASR_API_KEY` 的客户端执行以下命令。故障注入和短间隔换人使用确定性测试，避免依赖真实模型每次刚好输出同样的标点和停顿。

```bash
cd "$P"
"$PY" "$B/regression.py" remote "$D/samples" "$D/remote.json"
env -u ASR_API_KEY -u ASR_REMOTE_API_KEY -u ASR_REMOTE_BASE_URL "$PY" -m pytest -o addopts='' -q \
  tests/integration/test_offline_entries.py \
  tests/integration/test_offline_segments.py tests/unit/pipeline/test_diarization_offline.py \
  tests/unit/pipeline/test_offline_cancellation.py tests/unit/runtime/test_vllm_offline.py
```

### 验收标准

- 本地所有识别块失败时，直调抛错、任务失败、原生同步和 OpenAI 返回 500，经独立网关调用返回 502。部分失败只保留成功正文，失败段位置完整，`asr` 只提示一次。
- 两位说话人同在一个识别块，且词时间能明确区分换人时，按词边界分轮。无词时间且同段覆盖多人时不猜标签，缺少对应正文的说话人触发 `diarize`。
- 完整装配在中、英文短句上分别指定 `max_segment=1/2/5/30`，同步和异步结果逐字段一致。与同一后端的默认结果相比，正文、词序、词时间都不变，单个词超过上限时保留整个词。
- 每组核对健康检查、能力查询、实时握手和实际输出。HTTP 同步不新增任务，异步只新增一个，两个入口的转写结果逐字段相等，源音频摘要保持不变。另用双人录音同时关闭词时间和说话人，确认仍有正文，且不返回词、标签或告警。
- standard 完整组对九份样本加跑 Python 直调和 Python 任务。对 [S5 四份结果](s5-offline/async-20907e2.json)逐字段比较，只接受去掉上述误报和按 S7 参考轮次修正段标签与说话人列表。正文、段数、时间和词条仍须完全一致。
- vLLM 完整组对全部七份有声样本启用说话人分离，分别开启和关闭词时间。分段原文拼接须与全文逐字符一致，开启时每段必须有合法词条。四组权重故障对同七份样本关闭词时间，另用英文短句显式开启，必须保留正文与标签，仅提示一次 `with_words`。
- 六组均用指定英语的纯静音和纯噪声检查空结果。standard 完整组开启词时间，其他五组分别开关词时间。要求全文为空字符串、分段为空列表，无词条、说话人或缺项提示。vLLM 离线和实时的能力声明均需反映人声检测和已装配的能量 VAD。
- 每次先重算 [S7 归档指标](s7-acceptance/metrics.json)，再按[原判据](s7-acceptance/criteria.md)逐样本对照 S7 候选。错误字词、错轮、缺轮、漏切、误切均不得增加，已知双人不能合成一人。分段时间合法、全文与分段对应。应无词时间时连空的 `words` 字段也不能出现。

### 3090 验证记录

#### 主识别异常、同块换人和显式限长

2026-12-26，在独立工作目录用 `git archive` 导出的源码和 S1 权重运行。两个 Docker 镜像的 `APP_VERSION` 均取验收源码树的前十位 `dev-dc6d09289b`。构建使用仓库原有的两个 Dockerfile，复用依赖层。两个镜像在 Linux amd64 上的 `python3 -m pip check` 都通过。

| 检查 | 结果 |
|---|---|
| 主转写故障注入 | standard 批量失败且逐条重试均失败，四个原生入口和 OpenAI 兼容入口均报错。网关接入同一 OpenAI 路由时收到 502。成功批次后连续两块失败，保留成功正文、两个失败区间和一次 `asr` 提示。显式限长不会把失败占位符切入正文。 |
| 同块换人 | 受控的 4.8 秒双人用例，词对应的窗口依次为 A、A、B、B。standard 和 remote 均分为 A、B 两段。无词时间的混合段不挂标签，缺少对应正文时提示 `diarize`。单人对照保持一段。 |
| S7 词时间重放 | 对 61 段、726 个词逐段以 1、2、5、30 秒为上限重放，两条分段路径均完整保留原词。中文对话第二段在 2 秒上限下分为 4 段，依次保留 2、8、7、2 个词，末词仍在 10.58 秒结束。此项不重新推理。 |
| 本地六组装配 | 共 206 次离线调用、91 对 HTTP 同步与异步结果。四份双人录音的 57 轮无错轮、缺轮、漏切或误切。四组对齐权重故障均能保留转写。六组实时开关均与声明一致。 |
| vLLM 镜像 | RTX 3090 加载 Qwen3-ASR 1.7B、对齐器、CAM++ 和 Silero VAD 6.3。中、英、自动语种共 6 次静音与噪声请求均为空。原生实时分别以 20 ms 和 100 ms 发送，不产生无语音转写，短句均有一条 final。 |
| CPU 网关 | 独立 `qwen-asr-serve` 在 3090 上运行。网关未申请 GPU，未挂载 ASR 权重。纯转写、仅对齐、仅分离和双开四组的同步短句、异步对话均在重启前后相等。缺对齐器时保留正文。运行中上游 401 和断连均使同步请求返回 502、异步任务失败。 |
| 两个容器的完整装配 | 各 26 对同步与异步结果，包括 9 份样本的词时间开关和 8 组显式限长。四份双人录音开关词时间均保持 57 轮正确。中、英文短句各档时长都保留 17、6 个词。 |
| 三种后端四入口 | 英文短句限 1 秒、中文短句限 2 秒、中文对话、静音、噪声及短间隔换人开关词时间，共 3 × 7 × 4 份结果。每组 Python 直调、Python 任务、HTTP 同步和 HTTP 任务的业务字段相等。短间隔样本取 S1 英文对话前两轮，把中间 1 秒静音缩为 400 ms，指定 `max_segment=30`，三个后端开关词时间均得到 A、B 两轮。 |
| v2.4.2 迁移 | 从旧 CPU 容器创建任务并登记合成音色。新镜像读取原配置和数据副本，切换远端并新增任务后重启，旧结果、声纹及新增任务均可核对。恢复旧版本前两个数据库的 SHA-256 均与快照一致，回退后能匹配原声纹、读取旧任务和创建新任务，升级期间的新增记录未进入原快照。 |

3090 的独立测试环境运行 `python -m pytest`，1,526 项通过，覆盖率 86%。当前兼容脚本在 standard、本地 vLLM 和远端 CPU 网关均通过 11/11。v2.4.2 原脚本在 standard 和远端网关通过 9/9，本地 vLLM 通过 8/9。将同一个 `dashscope-realtime` 检查指向原版 v2.4.2 的 vLLM 服务，旧脚本也因收到 `sentence_end=false` 失败，当前脚本能从同一服务读到完整句子。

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
