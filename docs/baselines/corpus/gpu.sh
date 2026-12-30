#!/usr/bin/env bash
# 用 S1 配置独立启动本机 GPU 服务。测试结束后只关闭本次启动的进程。
set -euo pipefail
umask 077
baseline=()
if [[ $# == 3 && $2 == --baseline ]]; then
    baseline=(--baseline "$(realpath "$3")")
    set -- "$1"
fi
cd "$(dirname "$0")/../../.."
base="$PWD/docs/baselines"
py="$PWD/asr-service/venv/bin/python"
work="$PWD/.cache/corpus"
url=http://127.0.0.1:18785
profile=${1:-quick}
if [[ $# -gt 1 || ( "$profile" != quick && "$profile" != benchmark ) ]]; then
    echo "用法: bash $0 [quick|benchmark] [--baseline 历史报告.json]" >&2
    exit 2
fi
if curl --noproxy '*' -s --max-time 2 "$url/v2/health" -o /dev/null; then
    echo "18785 已有服务，连接现有实例请用 run.py --url $url" >&2
    exit 2
fi
mkdir -p "$work"
log="$work/server-$$.log"
ASR_API_KEY=$("$py" -c 'import secrets; print(secrets.token_hex(24))')
export ASR_API_KEY MODEL_SOURCE=manual HF_HUB_OFFLINE=1
cd asr-service
"$py" -m app.main --config "$base/s1-standard-gpu/config.yaml" \
    --host 127.0.0.1 --port 18785 --no-web --api-key "$ASR_API_KEY" >"$log" 2>&1 &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || true; wait "$pid" || true' EXIT
for ((i=0; i<180; i++)); do
    kill -0 "$pid" 2>/dev/null || break
    if curl --noproxy '*' -fs --max-time 2 "$url/v2/health" -o /dev/null; then
        "$py" "$base/corpus/run.py" "$profile" --url "$url" --local-specials "${baseline[@]}"
        exit 0
    fi
    sleep 1
done
echo "服务未就绪，请查看 $log" >&2
exit 2
