# Contributing to Qwen3-ASR Service

[English](#english) · [简体中文](#简体中文)

## English

We welcome bug reports, documentation fixes, tests and code, including **AI-assisted development**. A useful contribution explains what a user experienced and shows how to verify the change.

### From a report to a pull request

1. Start with a small, reproducible case. Include the revision, OS, backend, device, relevant options and expected versus actual behavior. For timing issues, show the affected segment, its words and `warnings`. Use synthetic or shareable audio.
2. Branch from `main`. Keep one concern per PR where practical. For a bug, reproduce it before the fix and add a regression test. Avoid sample IDs, transcript-specific rules or thresholds chosen to fit a recording.
3. Review generated code and dependencies yourself. If AI contributed substantially, describe what it helped with and how you verified the result. Keep private recordings, voiceprints, tokens and unredacted logs out of prompts and public reports. Before pushing, check the staged diff and the author email that Git will publish.
4. Follow the [development guide](docs/development_EN.md) for startup options, compatibility and packaging. Update both languages when behavior changes. Use a Conventional Commits prefix such as `fix`, `test` or `docs` and write the commit body in Chinese. Submit only material you can share under the [MIT license](LICENSE). Check upstream terms separately for data and models.

### Choose the checks that cover your change

The Bash examples start at the repository root. Follow the [environment setup](docs/development_EN.md#1-dev-environment) to create `asr-service/venv` with Python 3.12, runtime and test dependencies. Start with a focused test, then run the relevant suites.

```bash
(cd asr-service && venv/bin/python -m pytest -q --no-cov tests)
asr-service/venv/bin/python -B -m unittest discover -s docs/baselines/corpus -v
```

For protocol changes, run the [E2E smoke tests](asr-service/scripts/e2e/README.md). For UI or help changes, check [the browser tests](asr-service/tests/webui/README.md). Keep the [engineering regression](docs/baselines/README.md#当前分支回归) for API parity, backend combinations and failure handling. The fixed corpus complements these checks.

| When | Profile | Transcriptions | Audio | Special checks with all features |
|---|---|---:|---:|---|
| Daily service checks | Quick | 56 | 8m 46s | 3 diarization, 2 identity, 7 sound |
| Before release | Benchmark, including Quick | 157 | 25m 22s | 3 diarization, 4 identity, 9 sound |

Audio duration is the sum of the transcription inputs. The tests look for service regressions such as a lost short turn, duplicated text at a cut, a word outside the recording or sound events on silence. We use these samples for testing only. We do not train weights or rank models by recognition accuracy here.

### Run and compare

```bash
PY=asr-service/venv/bin/python
RUN=docs/baselines/corpus/run.py
"$PY" "$RUN" quick --prepare-only
"$PY" "$RUN" quick --url http://127.0.0.1:8765
```

Point `--url` at a test instance of the v2 service. Use `ASR_API_KEY` if it requires authentication. The first preparation needs FFmpeg with `flite` for generated speech. External samples download automatically. The runner verifies SHA-256 and reuses `.cache/corpus/audio/`. A complete cache contains 63 files for Quick or 166 for Benchmark. Use `--work-dir` to isolate the cache and reports for a run. Keep recordings and reports out of Git.

**Full GPU run.** On Linux with CUDA, prepare the [S1 configuration and weights](docs/baselines/s1-standard-gpu/README.md), including CAM++ and FSMN, plus PANNs 16k. The wrapper starts an isolated standard service on `127.0.0.1:18785` and stops it on exit. Choose the command for the occasion.

```bash
bash docs/baselines/corpus/gpu.sh quick
bash docs/baselines/corpus/gpu.sh benchmark
```

For real vLLM, use a separate [vLLM environment](docs/vllm-vs-standard_EN.md) and the [two-backend procedure](docs/baselines/README.md#复测真实-vllm). Keep the client in the standard environment. With `--local-specials`, the client tests identity against temporary in-memory references and runs sound tagging locally. Without it, identity checks are skipped and sound checks depend on the server. The three speaker-turn checks need both diarization and word timestamps on the service. Review skipped checks before comparing coverage.

Read the Markdown summary and JSON responses under `.cache/corpus/reports/`. Automatic comparison uses the earliest compatible passing run. To compare with a specific revision, append `--baseline path/to/report.json` to the same profile command. Match samples, backend, model, options and hardware. Compare standard and vLLM with their own baselines. RTF is the sum of timed transcription requests divided by input audio duration. Startup, preparation, warm-up and special checks are separate. The runner exits with `0` on a pass, `1` on failed checks or `2` if it cannot prepare or run the suite.

### What is in the corpus?

The [manifest](docs/baselines/corpus/samples.json) records sources, sample IDs and hashes. The [runner notes](docs/baselines/README.md#固定语料回归) explain generation, mixing, attribution and failure criteria.

| Source | Coverage |
|---|---|
| [S7 fixtures](docs/baselines/s7-acceptance/criteria.md) and [CAM++ examples](https://modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common) | Generated speech, silence, noise, Chinese dialogue, identity checks and second turns of 0.75, 1 and 3 seconds |
| [Open ASR multilingual](https://huggingface.co/datasets/hf-audio/open-asr-leaderboard-multilingual-datasets) | AISHELL-1 (Mandarin) and FLEURS (Mandarin, German, Spanish and Vietnamese). Benchmark also reuses AISHELL-1 for identity checks |
| [Open ASR short form](https://huggingface.co/datasets/hf-audio/open-asr-leaderboard) | AMI, GigaSpeech, VoxPopuli and paired clean/noisy URGENT 2024 clips |
| [Voice Code Bench](https://huggingface.co/datasets/besimple-ai/voice-code-bench) and [MultiTalkBench](https://huggingface.co/datasets/MultiTalk/MultiTalkBench) | Benchmark adds three English dictations and a 194.4-second mix of four Mandarin speakers |
| [ESC-10 from ESC-50](https://github.com/karolpiczak/ESC-50/tree/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6) | Sound events and scene boundaries. See [attribution and license](https://github.com/karolpiczak/ESC-50/blob/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6/LICENSE) |

### What to include in the PR

Give the reproduction steps, root cause, fix and remaining limitations. List commands, tested environments, skipped checks and the reason for each skip. For inference changes, include results from the affected hardware when available. Report the baseline revision, failures, warnings, changed responses and timing separately. A passing run can still contain a degraded result worth explaining. Share a short, redacted comparison.

---

## 简体中文

欢迎提交问题、改进文档、补充测试或贡献代码，也欢迎**使用 AI 辅助开发**。请说明用户遇到了什么问题，以及怎样验证改动。

### 从复现到提交

1. 提供最小复现步骤，注明提交号、操作系统、后端、设备、关键参数、预期和实际表现。时间戳问题请附相关分段、词时间和 `warnings`。优先用合成音频或获准分享的录音。
2. 从 `main` 创建分支，尽量让一个 PR 解决一个问题。修复前先复现并补回归用例。避免按样本编号、特定文本或单条录音调参。
3. 自行审查 AI 生成的代码和依赖。AI 深度参与时，请在 PR 中简述它协助了哪些工作、你如何验证。不要把私有录音、声纹、密钥或未脱敏日志放进提示词或公开报告。推送前检查暂存的改动和 Git 将公开的作者邮箱。
4. 启动参数、兼容接口和打包约定见[开发指南](docs/development.md)。对外行为变化时同步更新中英文文档。提交信息使用 `fix`、`test`、`docs` 等 Conventional Commits 前缀，正文用中文。请确保有权按本项目的 [MIT 许可证](LICENSE)提交相关内容。数据和模型另需核对上游条款。

### 选择适合改动的测试

以下 Bash 示例均从仓库根目录开始。按[环境说明](docs/development.md#1-开发环境)用 Python 3.12 建立 `asr-service/venv`，安装运行和测试依赖。先跑直接覆盖改动的用例，再跑相关测试套件。

```bash
(cd asr-service && venv/bin/python -m pytest -q --no-cov tests)
asr-service/venv/bin/python -B -m unittest discover -s docs/baselines/corpus -v
```

协议改动请跑[端到端冒烟](asr-service/scripts/e2e/README.md)。网页或帮助中心改动请看[浏览器检查](asr-service/tests/webui/README.md)。接口一致性、后端组合和故障处理继续使用[工程回归](docs/baselines/README.md#当前分支回归)，固定语料用来补充真实录音场景。

| 运行时机 | 档位 | 转写 | 音频时长 | 完整专项 |
|---|---|---:|---:|---|
| 日常回归 | Quick | 56 条 | 8 分 46 秒 | 分人 3 项、身份识别 2 项、声音事件 7 项 |
| 发版前 | Benchmark，含 Quick | 157 条 | 25 分 22 秒 | 分人 3 项、身份识别 4 项、声音事件 9 项 |

时长为转写输入的音频总长。重点排查极短发言漏分、切字重复、词时间越界、静音误报事件等服务问题。这些样本仅用于回归，不用于训练权重或给模型识别能力排名。

### 运行和对比

```bash
PY=asr-service/venv/bin/python
RUN=docs/baselines/corpus/run.py
"$PY" "$RUN" quick --prepare-only
"$PY" "$RUN" quick --url http://127.0.0.1:8765
```

用 `--url` 指向 v2 测试服务。启用鉴权时通过 `ASR_API_KEY` 提供密钥。首次生成语音需要支持 `flite` 的 FFmpeg。外部样本自动下载并核对 SHA-256，复用 `.cache/corpus/audio/` 缓存。Quick 完整缓存为 63 个文件，Benchmark 为 166 个。可用 `--work-dir` 指定独立的缓存和报告目录。请勿提交录音和报告。

**完整 GPU 回归。** 在 Linux CUDA 主机上准备 [S1 配置和权重](docs/baselines/s1-standard-gpu/README.md)（含 CAM++ 和 FSMN），另备 PANNs 16k。脚本在 `127.0.0.1:18785` 启动独立的 standard 服务，结束后自动关闭。按场景选择一条命令。

```bash
bash docs/baselines/corpus/gpu.sh quick
bash docs/baselines/corpus/gpu.sh benchmark
```

真实 vLLM 使用[独立环境](docs/vllm-vs-standard.md)，按[双后端复测步骤](docs/baselines/README.md#复测真实-vllm)启动。客户端仍使用 standard 环境。开启 `--local-specials` 时，客户端用内存里的临时参照做身份识别，并在本机执行声音事件测试。关闭时跳过身份识别，声音事件取决于服务能力。三项换人测试需要服务同时提供分人和词时间。对比前先确认跳过了哪些项目。

在 `.cache/corpus/reports/` 查看 Markdown 摘要和 JSON 原始响应。默认对比最早通过且兼容的记录。要指定历史版本，在同档命令后追加 `--baseline path/to/report.json`。保持样本、后端、模型、选项和硬件一致，standard 和 vLLM 分别与各自基线比较。实时因子 RTF 等于正式转写请求总耗时除以输入音频总时长。启动、准备、预热和专项耗时分开看。退出码 `0` 表示通过，`1` 表示发现异常，`2` 表示准备或运行条件不满足。

### 语料来源

[样本清单](docs/baselines/corpus/samples.json)记录来源、样本 ID 和摘要。[回归说明](docs/baselines/README.md#固定语料回归)列出了生成方式、混音、署名和失败判据。

| 来源 | 覆盖场景 |
|---|---|
| [S7 工程样本](docs/baselines/s7-acceptance/criteria.md)与 [CAM++ 示例](https://modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common) | 合成语音、静音、噪声、中文对话、声纹身份核对，以及第二人只说 0.75 秒、1 秒和 3 秒的换人场景 |
| [Open ASR 多语种](https://huggingface.co/datasets/hf-audio/open-asr-leaderboard-multilingual-datasets) | AISHELL-1 普通话及 FLEURS 普通话、德语、西班牙语和越南语。Benchmark 还复用 AISHELL-1 做声纹对照 |
| [Open ASR 短音频](https://huggingface.co/datasets/hf-audio/open-asr-leaderboard) | AMI、GigaSpeech、VoxPopuli 和 URGENT 2024 的干净与带噪成对录音 |
| [Voice Code Bench](https://huggingface.co/datasets/besimple-ai/voice-code-bench) 与 [MultiTalkBench](https://huggingface.co/datasets/MultiTalk/MultiTalkBench) | Benchmark 增加 3 条英文口述和 194.4 秒的中文四人会议混音 |
| [ESC-50 中的 ESC-10](https://github.com/karolpiczak/ESC-50/tree/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6) | 声音事件和场景边界，见[署名与许可](https://github.com/karolpiczak/ESC-50/blob/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6/LICENSE) |

### PR 需要说明什么

简述复现步骤、根因、修复方式和剩余限制。列出实际执行的命令、测试环境、跳过的检查和原因。推理改动尽量在目标硬件上实测，分别报告基线版本、异常、提示、输出变化和耗时。测试通过后仍需检查功能降级。公开回复只附脱敏后的简短对比。
