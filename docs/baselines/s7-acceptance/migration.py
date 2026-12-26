"""在隔离实例用 v2.4.2 已有的 HTTP 调用验证历史和声纹。状态文件只留在临时目录。"""
import hashlib
import io
import json
from pathlib import Path
import sys
import time
import wave

from gateway import client


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


def submit(http, clip):
    task = http.post("/v1/asr", files={"file": clip}, data={"language": "en"}).raise_for_status().json()
    deadline = time.monotonic() + 240
    while task.get("status", "pending") in ("pending", "processing"):
        assert time.monotonic() < deadline
        time.sleep(0.2)
        task = http.get("/v1/asr/" + task["task_id"]).raise_for_status().json()
    assert task["status"] == "completed" and task["result"]["full_text"].strip()
    return task["task_id"], digest(task["result"])


stage, folder, tmp = sys.argv[1:]
assert stage in ("original", "local", "upgrade", "restart", "rollback")
state = Path(tmp) / "state.json"
path = Path(folder) / "short.wav"
assert hashlib.sha256(path.read_bytes()).hexdigest() == "7391c1a5dfa13b390080c10da315d015317160685727e937f2763a7c7ef278c9"
clip = (path.name, path.read_bytes(), "audio/wav")
# 单音色 flite 合成样本重复三遍达到登记时长，不采集真人声纹。
out = io.BytesIO()
with wave.open(str(path)) as orig, wave.open(out, "wb") as wav:
    wav.setparams(orig.getparams())
    wav.writeframes(orig.readframes(orig.getnframes()) * 3)
voice = ("slt.wav", out.getvalue(), "audio/wav")
with client() as http:
    def get(url):
        return http.get(url).raise_for_status().json()

    health = get("/v2/health")
    assert health["speaker_db_enabled"]
    assert health["asr_backend"] == ("remote" if stage in ("upgrade", "restart") else "openvino")
    if stage == "original":
        assert not state.exists()
        assert get("/v2/speakers")["total"] == get("/v2/tasks?history=true")["total"] == 0
        data = {"name": "s7-flite", "consent": "true"}
        enrolled = http.post("/v2/speakers", data=data, files={"files": voice}).raise_for_status().json()
        sid = enrolled["speaker_id"]
        old, fingerprint = submit(http, clip)
        saved = dict(sid=sid, old=old, result=fingerprint, speaker=digest(get("/v2/speakers/" + sid)))
        state.write_text(json.dumps(saved))
    saved = json.loads(state.read_text())
    sid, old = saved["sid"], saved["old"]
    assert get("/v2/speakers")["speakers"][0]["id"] == sid
    assert digest(get("/v2/speakers/" + sid)) == saved["speaker"]
    match = http.post("/v2/speakers/identify", files={"file": voice}).raise_for_status().json()
    assert match["matched"] and match["speaker_id"] == sid
    for prefix in ("/v1/asr/", "/v1/tasks/", "/v2/tasks/"):
        task = get(prefix + old)
        assert task["status"] == "completed" and digest(task["result"]) == saved["result"]
    ids = {t["task_id"] for t in get("/v2/tasks?history=true")["tasks"]}
    assert ids == ({old, saved["new"]} if stage == "restart" else {old})
    if stage == "upgrade":
        saved["new"], saved["new_result"] = submit(http, clip)
        state.write_text(json.dumps(saved))
    elif stage == "restart":
        assert digest(get("/v1/asr/" + saved["new"])["result"]) == saved["new_result"]
    elif stage == "rollback":
        assert saved["new"] not in ids
        submit(http, clip)
    print(json.dumps(dict(stage=stage, backend=health["asr_backend"], history_before=len(ids),
                          original_equal=True, speaker_equal=True, matched=True,
                          new_task_submitted=stage in ("original", "upgrade", "rollback"))))
