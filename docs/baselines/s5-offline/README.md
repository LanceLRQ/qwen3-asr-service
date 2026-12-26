# S5 离线四入口验收

2026-12-26，在 RTX 3090 24 GiB 上对照 `feature/asr-capability-evolution` 的 `20907e2` 与本次工作区。两份代码使用独立的临时目录，复用同一套环境和权重。standard 使用 Python 3.12、torch 2.5.1+cu121、Qwen3-ASR 1.7B、0.6B 对齐器、FSMN VAD 和 CAM++。五个[权重文件](../s1-standard-gpu/weights.sha256)的 SHA-256 均通过校验。

## 验收结果

| 项目 | 验证方法与结果 |
| --- | --- |
| S5-01 请求与结果 | [选项测试](../../../asr-service/tests/unit/utils/test_offline_options.py)覆盖省略、开关三态、类型和数值边界。`zh`、`zh-CN`、`Chinese` 均传入 `Chinese`，未知语种回退自动检测。非法选项不提交、不推理。静音和多段按同一[结果结构](../../api/v2/tasks.md#结果结构)读取。 |
| S5-02 Python 装配 | [装配测试](../../../asr-service/tests/unit/runtime/test_offline.py)在三种模式分别以同一引擎处理两份文件，加载、卸载各一次。禁止创建 FastAPI、任务管理器和任务库后仍可直调。异步提交可先返回编号，再读进度、等待或取消。成功、失败和取消均保留源文件。 |
| S5-03 资源与取消 | [同步控制](../../../asr-service/tests/unit/api/test_sync_asr.py)和[分块取消](../../../asr-service/tests/unit/pipeline/test_offline_cancellation.py)覆盖双向竞争、断连、超时和异常。离线并发上限为 1，队列等待，直调忙时拒绝。取消后不启动下一块、声纹登记或音频标注，已开始的计算退出后回收文件和名额。关停先等任务终态，再等实时线程退出后卸载共享引擎。 |
| S5-04 原生 HTTP | 仅 v2 注册 `POST /v2/asr/sync`。测试覆盖 400、401、413、422、500、502、503、504 及断连。六种[上游错误](../../../asr-service/tests/unit/api/test_s204_remote_failures.py)均返回通用 502，无密钥或响应正文。开启鉴权和 SQLite 时，同步请求的列表及数据库增量为 0，成功提交一个任务各增加 1。 |
| S5-05 四入口与兼容性 | [48 项确定性用例](../../../asr-service/tests/integration/test_offline_entries.py)全部通过。standard、remote、本地 vLLM 各覆盖短句、多块、静音、未装配能力。每组四个入口逐字段匹配同一预期，核对任务增量、源文件和工作目录。真机与旧客户端结果见下文。 |

## 真实后端对照

使用 [S1 配置](../s1-standard-gpu/config.yaml)和[合成样本](../s1-standard-gpu/samples.json)。四个入口均传入 `language=en`、`with_words=true`、`diarize=true`、`with_punc=true`。标点恢复未装配，每次均返回 `warnings=["with_punc"]`。HTTP 启用鉴权和独立任务库，Python 进程不使用该库。

[原分支异步结果](async-20907e2.json)保留同参数请求的完整 `result`。[本次对照记录](results.json)包含输入摘要、请求、能力、四份结果的 SHA-256、任务增量、全文和统计。比较对象为 Python 直调返回值、Python 任务的 `result`、HTTP 同步响应体和 HTTP 任务的 `result`，排除任务编号、状态、进度和耗时。每份样本的四份结果均与原分支逐字段相等，包括词时间和说话人标签。

| 样本 | 时长（秒） | 段数 | 词数 | 说话人标签 | 与原分支不同的字段数 |
| --- | ---: | ---: | ---: | --- | ---: |
| 短句 | 3.925 | 1 | 6 | A | 0 |
| 双音色对话 | 9.765 | 3 | 18 | A | 0 |
| 静音 | 5 | 0 | 0 | 无 | 0 |
| 长音频 | 88.65 | 30 | 180 | A、B、C | 0 |

双音色对话只识别出一人，长音频分为三簇，与 [S1 记录](../s1-standard-gpu/README.md)及原分支一致。上述比较检验接口一致性，不能据此推断识别准确率提高。

- 长同步请求期间，健康检查返回 200，竞争的同步请求返回 503，异步任务在名额释放后完成。v1 提交的任务可用旧别名查询、用 v2 取消。客户端等待 0.45 秒后主动断连，推理退出后上传目录清空，下一次短句成功。
- 重启后，内存列表为空，`history=true` 读取了上一次的 11 条记录，历史详情可查。预设 `--sync-timeout 1` 时，长音频在 1.013 秒收到 504，随后短句返回 200，两次合计新增 0 条记录。计时从上传完成并提交到推理线程开始。
- 额外使用 CPU 上的 remote 入口调用同机独立的 OpenAI 兼容服务，另在 vLLM 0.14.0、torch 2.9.1 环境用本地模型运行短句。两种模式的 Python 直调、任务结果分别一致。完整真机四入口对照使用 standard。
- 本地 vLLM 复用 S1 配置并指定 `--serve-mode vllm --gpu-memory-utilization 0.45 --vllm-max-model-len 4096`。退出 Python 上下文 3 秒后，原占 9,524 MiB 的推理子进程已退出。主进程仍存活时，显存占用从 2,150 MiB 降至 364 MiB，PyTorch 张量占用约 18 MiB，保留约 36 MiB。进程退出后整卡恢复至初始 13 MiB。运行时仍打印分词器正则提示及 NCCL 进程组退出警告，本轮未改动依赖或模型配置。
- 当前 `scripts/e2e/compat_e2e.py` 通过 11/11，包括原生 v2 任务和实时、OpenAI 与 DashScope。用 `v2.4.2` 标签的原版脚本复测，9/9 通过。该标签的 `offline.js` 和 `common.js` 与工作区相同。在 Node 中执行原版 `offline.js`，替代页面挂载和控件，向真实服务上传、轮询、打开历史详情和取消，均通过。未检查浏览器渲染。

## 复现

此处复现 S5 的 `d7a7be7845755e9255954eeeaeca9f5f2f4da35e`。脚本保留当时的 `with_punc` 提示和说话人预期。请按[历史复现步骤](../README.md#历史复现)准备同版本服务与客户端，再从该版本根目录运行下列命令。验证新代码请用[当前分支回归](../README.md#当前分支回归)。

将下列命令中的 `D` 和临时测试密钥提供给另一终端。只在隔离的回环测试服务中使用 `--compat-fetch-allow-private`，供 DashScope SDK 获取本机样本。

```bash
cd asr-service
B=../docs/baselines/s1-standard-gpu
D=$(mktemp -d)
export ASR_API_KEY="$(venv/bin/python -c 'import secrets; print(secrets.token_hex(24))')"
sha256sum -c "$B/weights.sha256"
venv/bin/python "$B/samples.py" "$D/samples" > "$D/samples.json"
cmp "$B/samples.json" "$D/samples.json"
HF_HUB_OFFLINE=1 venv/bin/python -m app.main --config "$B/config.yaml" \
  --host 127.0.0.1 --port 18785 --api-key "$ASR_API_KEY" \
  --enable-task-store --task-db-path "$D/web.db" \
  --enable-dashscope-api --compat-fetch-allow-private
```

在另一终端的 `asr-service` 目录下串行执行。对照脚本还会加载一个 Python 模型实例。跨环境的字词或时间差异会触发原分支对照断言，可用输出文件定位样本。

```bash
HF_HUB_OFFLINE=1 PYTHONPATH=. venv/bin/python ../docs/baselines/s5-offline/capture.py \
  "$D/samples" "$D/results.json"
scripts/e2e/.venv/bin/python scripts/e2e/compat_e2e.py --base-url http://127.0.0.1:18785 \
  --api-key "$ASR_API_KEY" --audio "$D/samples/short.wav"
git show v2.4.2:asr-service/scripts/e2e/compat_e2e.py > "$D/compat-v242.py"
scripts/e2e/.venv/bin/python "$D/compat-v242.py" --base-url http://127.0.0.1:18785 \
  --api-key "$ASR_API_KEY" --audio "$D/samples/short.wav"
```

全量回归使用 `venv/bin/python -m pytest -o addopts='' -q --tb=short`，原分支 1,188 项通过，本次工作区 1,313 项通过。单独执行矩阵可在命令后追加 `tests/integration/test_offline_entries.py`。接入示例见 [Python](../../development.md#在-python-中调用离线流程)、[同步转写](../../api/v2/transcription.md#同步转写)和[任务提交与取消](../../api/v2/tasks.md)。
