"""采集启动证据，核对容器版本、辅助权重、挂载、机密和缓存（在 Docker 宿主机运行）。"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from gateway import client


container, version, mode, output = sys.argv[1:]
image = os.environ["ASR_CPU_IMAGE"]


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, stderr=subprocess.STDOUT)


info, = json.loads(docker("inspect", container))
meta, = json.loads(docker("image", "inspect", image))
assert info["Image"] == meta["Id"] and not info["HostConfig"]["DeviceRequests"]
assert {m["Destination"] for m in info["Mounts"]} >= {"/app/" + k for k in ("data", "logs", "models", "config.yaml")}
with client() as http:
    root = http.get("/").raise_for_status().json()
    health = http.get("/v2/health").raise_for_status().json()
    assert root["version"] == version
    assert health["status"] == "ready" and health["device"] == "cpu"
    assert health["asr_backend"] == ("openvino" if mode == "local" else "remote")
    assert health["align_enabled"] == (mode in ("align", "both"))
    assert health["speaker_enabled"] == (mode in ("speaker", "both"))

dirs = docker("exec", container, "ls", "-1", "/app/models").splitlines()
assert ("asr" in dirs) == (mode == "local")
logs = docker("logs", container)
assert all(secret not in logs for secret in (os.environ["ASR_API_KEY"], os.environ["ASR_REMOTE_API_KEY"],
                                              "s7-private-message"))
assert "开始下载" not in logs
if mode != "local":
    assert "/app/models/asr/" not in logs and health["model_size"] is None
    assert ("/app/models/align/" in logs) == (mode in ("align", "both", "missing"))
    assert ("/app/models/speaker/" in logs) == (mode in ("speaker", "both"))
assert not docker("exec", container, "find", "/tmp/qwen3-asr-service/", "-type", "f")
# 仅出具允许的模型日志片段，不导出环境、配置、请求头或其他日志。
lines = [line for line in logs.splitlines()
         if re.search(r"运行配置: device=|模型已存在: /app/models/|独立对齐器加载失败|VAD 模型已加载|说话人 embedding 模型已加载", line)]
record = dict(image=image, digest=info["Image"], platform=meta["Os"] + "/" + meta["Architecture"],
              version=version, device=health["device"], gpu_requested=False, backend=health["asr_backend"],
              models=dirs, started_at=info["State"]["StartedAt"], align=health["align_enabled"],
              speaker=health["speaker_enabled"], cached_files=0, startup=lines)
Path(output).write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
print(mode, version, "audit OK")
