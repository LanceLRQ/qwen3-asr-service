# S7 复现步骤

以下命令从含验收脚本的仓库根目录执行。网关运行时固定为 `bf589ad4dda9e7a10c8a0dc47aa18a10be4675fa`。另需 `20907e2`、`v2.4.2`、Linux Docker Engine 与 Compose、cgroup v2、nvidia-smi、支持 flite 的 FFmpeg、Node.js 和支持 `--retry-all-errors` 的 curl。测试客户端用 Python 3.12、httpx、NumPy、websockets 16，执行脚本时保留断言。用独占环境和一次性密钥，确保挂载目录与现有服务分开。

## 建立隔离环境

`MODELS` 指向模型根目录。先导出 `ASR_API_KEY`、`ASR_REMOTE_API_KEY`，分别用于客户到网关和网关到上游。上游仅绑定容器可达的测试地址。本轮 Linux 上 `docker0` 为 `172.17.0.1`，其他机器按实际路由替换。

```bash
set -eu
: "${MODELS:?}" "${ASR_API_KEY:?}" "${ASR_REMOTE_API_KEY:?}"
export P="$PWD/docs/baselines/s7-acceptance" W=$(mktemp -d)
export GATEWAY=http://127.0.0.1:18785 ASR_CPU_BIND=127.0.0.1:18785 MODEL_SOURCE=manual
export ASR_CPU_IMAGE=asr-s7:bf589ad4dd-cpu ASR_REMOTE_BASE_URL=http://host.docker.internal:18764/v1
export UPSTREAM_IP=172.17.0.1
mkdir -p "$W"/{src,base,audio,run/docker,run/asr-service/{models,logs,data},out}
git archive bf589ad4dd | tar -xf - -C "$W/src"
git archive 20907e2 asr-service/app | tar -xf - -C "$W/base"
(cd "$W/src" && docker build --no-cache --build-arg APP_VERSION=dev-bf589ad4dd \
  -f docker/Dockerfile.cpu -t "$ASR_CPU_IMAGE" .)
docker run --rm --entrypoint python "$ASR_CPU_IMAGE" -m pip check
cp "$W/src/docker/docker-compose.cpu.yml" "$W/run/docker/"
cd "$W/run/asr-service"
mkdir -p models/vad
cp -a "$MODELS/vad/fsmn" models/vad/
cp "$W/src/asr-service/config.remote.example.yaml" config.yaml
cd -
python docs/baselines/s1-standard-gpu/samples.py "$W/audio" >"$W/s1.json"
python "$P/samples.py" "$W/audio" "$MODELS/speaker/campplus/examples" >"$W/out/samples.json"
cmp "$P/samples.json" "$W/out/samples.json"
C="$W/run/docker/docker-compose.cpu.yml"
Y="$W/run/asr-service/config.yaml"
dc() { docker compose -p s7verify -f "$C" "$@"; }
up() { dc up -d --force-recreate --no-build --pull never; }
```

每次 `up` 或 `dc restart` 后等 `curl -fsS "$GATEWAY/v2/health"` 返回 ready，再运行对应探针。预期启动失败时用 `dc logs --tail=20` 查看原因并 `dc down`，避免反复重启。只保存允许字段，日志不要原样外传。

## 受控上游

1. 在同一环境另开进程 `python "$P/controlled.py" "$UPSTREAM_IP" "$W/deny"`。网关设 `export ASR_REMOTE_BASE_URL=http://host.docker.internal:18765/v1`。仅启动网关时将上游密钥换成无效测试值，核对启动日志 HTTP 401。还原密钥，改为无监听的端口，核对连接失败。两次均不应 ready。
2. 恢复 18765，目录中只有 FSMN。在 `"$Y"` 里设 `remote_enable_align: true`。执行 `up`，核对启动降级和 `word_timestamps=false`。保持网关运行，按下列顺序检查。另可在鉴权失败和停服阶段运行[联调工具的故障模式](ascend.md)。

```bash
python "$P/gateway.py" missing "$W/audio" "$W/out/missing.json"
touch "$W/deny"
python "$P/gateway.py" auth "$W/audio" "$W/out/auth.json"
unlink "$W/deny"
# 此处停止 controlled.py 再继续
python "$P/gateway.py" disconnect "$W/audio" "$W/out/disconnect.json"
python "$P/container.py" "$(dc ps -q asr)" dev-bf589ad4dd missing "$W/out/missing-audit.json"
dc down
```

## 真实文件服务、重启与质量

按 [S2 命令](../s2-qwen-http/README.md) 启动 Qwen3-ASR 1.7B。将参数 `--host` 改为测试地址，`ASR_PROBE_KEY` 使用上游测试密钥。核对 [S1 权重](../s1-standard-gpu/weights.sha256)。加入两个辅助模型，保持目录中没有 `asr`。每种组合均执行一次以下命令，`mode` 分别为 `plain`、`align`、`speaker`、`both`。示例使用 GNU sed。

```bash
export ASR_REMOTE_BASE_URL=http://host.docker.internal:18764/v1
M="$W/run/asr-service/models"
mkdir -p "$M/align" "$M/speaker"
cp -a "$MODELS/align/0.6b" "$M/align/"
cp -a "$MODELS/speaker/campplus" "$M/speaker/"
for mode in plain align speaker both; do
  cp "$W/src/asr-service/config.remote.example.yaml" "$Y"
  case "$mode" in align|both) sed -i 's/remote_enable_align: false/remote_enable_align: true/' "$Y" ;; esac
  case "$mode" in speaker|both) sed -i 's/enable_speaker: false/enable_speaker: true/' "$Y" ;; esac
  up
  for phase in start restart; do
    if [ "$phase" = restart ]; then dc restart; fi
    curl -fsS --retry 45 --retry-delay 1 --retry-all-errors "$GATEWAY/v2/health" -o /dev/null
    python "$P/gateway.py" "$mode" "$W/audio" "$W/out/$mode-$phase.json"
    python "$P/container.py" "$(dc ps -q asr)" dev-bf589ad4dd "$mode" "$W/out/$mode-$phase-audit.json"
  done
  cmp "$W/out/$mode-start.json" "$W/out/$mode-restart.json"
done
```

在最后一次 `both` 实例关闭前，可用本轮 NVIDIA 测试条件复核文件协议。客户端直连地址使用宿主机可达的 IP，覆盖仅对下列进程生效。以下命令包含未知模型和错误凭据，只在获授权的独占环境运行。调试其他上游先阅读[联调清单](ascend.md)。

```bash
ASR_REMOTE_BASE_URL="http://$UPSTREAM_IP:18764/v1" \
  python "$P/ascend.py" --authorized --gateway "$GATEWAY" --negative --model qwen3-asr \
  --short "$W/audio/zh-short.wav" --long "$W/audio/zh-long.wav" --out "$W/out/qwen.json"
dc down
```

本地对照另用只含 OpenVINO 0.6B、FSMN 和 CAM++ 的模型副本，恢复 standard，`model_size: 0.6b`，关闭对齐、说话人和 Web UI。按上述两阶段调用 `gateway.py local` 和 `container.py` 的 local 模式。本地验证完成后执行 `dc down`，换回仅含 FSMN、CAM++ 和对齐器的模型目录，恢复循环最后一轮的双开配置。基线与候选的应用目录不同，基础镜像、入口、参数、权重、硬件和输入一致。基线不解析地址环境变量，故两版都把地址写入同一份配置。先以英文短句预热独立上游。按[固定口径](criteria.md)先基线再候选，各轮串行，只在最后两轮之间复用网关进程。

```bash
printf '\nremote_base_url: %s\n' "$ASR_REMOTE_BASE_URL" >>"$Y"
cat >"$W/base.yml" <<EOF
services:
  asr:
    volumes:
      - $W/base/asr-service/app:/app/app:ro
EOF
dc -f "$W/base.yml" up -d --no-build --pull never --force-recreate
curl -fsS --retry 45 --retry-delay 1 --retry-all-errors "$GATEWAY/v2/health" -o /dev/null
python "$P/capture.py" "$W/audio" "$W/out/baseline.json" --container "$(dc ps -q asr)"
up
curl -fsS --retry 45 --retry-delay 1 --retry-all-errors "$GATEWAY/v2/health" -o /dev/null
python "$P/capture.py" "$W/audio" "$W/out/candidate.json" --container "$(dc ps -q asr)"
python "$P/capture.py" "$W/audio" "$W/out/sync.json" --container "$(dc ps -q asr)" --sync
python "$P/score.py" "$W/out" >"$W/out/metrics.json"
dc down
```

已归档的数据无需启动模型即可复算。执行 `python "$P/score.py" "$P" >"$W/replayed.json" && cmp "$W/replayed.json" "$P/metrics.json"`。实时测试另开终端，见[逐协议命令](realtime.md)。昇腾另见[授权与联调清单](ascend.md)。

## 旧客户端与迁移

`python "$P/migration.py" STAGE "$W/audio" "$W"` 使用 v2.4.2 已有的 v1 和 v2 请求，临时状态在 `$W/state.json`，不归档任务 ID、声纹 ID 或模板。每次换数据目录都先停机。不要用生产库做演练。

1. `original` 用官方 `lancelrq/qwen3-asr-service:2.4.2-cpu` 和空数据目录。使用 standard 0.6B，关闭对齐和 Web，打开 `enable_task_store`、`enable_speaker`、`enable_speaker_db`、`enable_stream`，设置 `speaker_auto_enroll: false`。应用与旧版相同的入站密钥。登记的样本为同一份 S1 单音色短句重复三遍。停机，复制配置和整个 data 目录，记录文件 SHA-256，分别准备原配置验证、升级和回退副本。
2. `local` 用新镜像读原配置与数据副本，核对旧结果、模板与重新识别。换一份数据副本运行 `upgrade`，选 remote 双开、声纹库和原登记策略。重启后运行 `restart`。原任务和新增任务均应可查，旧结果及声纹详情摘要不变。
3. 在隔离且仅绑定回环、启用鉴权的实例验证旧 SDK。临时启用两个兼容开关和 `compat_fetch_allow_private: true`，让容器读取旧客户端临时提供的内网 WAV。只对可信的演练实例开放，演练后关闭。导出 `git archive v2.4.2 asr-service/scripts/e2e | tar -xf - -C "$W"`，按旧版依赖安装客户端，运行下列命令。只保留通过计数，检查网关日志无查询凭据。
4. `rollback` 停止新服务另存新增数据。校验旧快照哈希，恢复 v2.4.2 编排、固定旧镜像、原配置和原数据副本。须能读取原任务与声纹、提交新任务，升级时写入的任务 ID 不在快照。停掉实验容器与推理进程。

```bash
python "$W/asr-service/scripts/e2e/compat_e2e.py" --base-url "$GATEWAY" \
  --api-key "$ASR_API_KEY" --serve-host "$UPSTREAM_IP" --audio "$W/audio/zh-short.wav"
```
