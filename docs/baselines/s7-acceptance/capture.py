"""从专用 Docker 网关串行采集。仅保存已核对的 S7 公共样本结果，资源为整轮峰值。"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time

from gateway import client, transcribe


parser = argparse.ArgumentParser()
parser.add_argument("audio", type=Path)
parser.add_argument("out", type=Path)
parser.add_argument("--container", required=True)
parser.add_argument("--sync", action="store_true")
args = parser.parse_args()
samples = json.loads(Path(__file__).with_name("samples.json").read_text())
results = {}
with client() as http, tempfile.TemporaryFile("w+") as gpu:
    health = http.get("/v2/health").raise_for_status().json()
    assert health["device"] == "cpu" and health["asr_backend"] == "remote"
    assert health["align_enabled"] and health["speaker_enabled"]
    monitor = subprocess.Popen(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits",
                                "--loop-ms=200"], stdout=gpu)
    try:
        for name, ref in samples.items():
            path = args.audio / f"{name}.wav"
            assert hashlib.sha256(path.read_bytes()).hexdigest() == ref["sha256"]
            started = time.monotonic()
            result = transcribe(http, path, sync=args.sync, language="zh" if name.startswith("zh-") else "en",
                                with_words=True, diarize=True)
            elapsed = round(time.monotonic() - started, 3)
            results[name] = {"client_s": elapsed, "result": result}
            print(name, elapsed, len(result["segments"]), result.get("warnings", []), flush=True)
    finally:
        monitor.terminate()
        monitor.wait(timeout=10)
    gpu.seek(0)
    peak = max(int(line) for line in gpu if line.strip().isdigit())
memory = subprocess.check_output(["docker", "exec", args.container, "cat", "/sys/fs/cgroup/memory.peak"])
record = dict(endpoint="/v2/asr/sync" if args.sync else "/v2/asr", gpu_peak_mib=peak,
              container_lifetime_peak_mib=round(int(memory) / 2**20, 2), samples=results)
args.out.write_text(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
