"""对比同一模型的四个离线入口，参数为 S1 样本目录和输出文件。"""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import httpx

from app.offline import open_offline


def digest(result):
    data = json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def main(samples, output):
    baseline = Path(__file__).resolve().parents[1] / "s1-standard-gpu"
    manifest = json.loads((baseline / "samples.json").read_text())
    original = json.loads(Path(__file__).with_name("async-20907e2.json").read_text())
    headers = {"Authorization": "Bearer " + os.environ["ASR_API_KEY"]}
    with httpx.Client(base_url="http://127.0.0.1:18785", headers=headers, timeout=180,
                      trust_env=False) as http, open_offline(["--config", str(baseline / "config.yaml")]) as service:
        health = http.get("/v2/health").raise_for_status().json()
        assert health["device"] == "cuda" and health["model_size"] == "1.7b"
        assert all(health["capabilities"][k] == v for k, v in service.capabilities.items())
        evidence = {"capabilities": service.capabilities, "samples": {}}

        def count():
            return http.get("/v2/tasks").raise_for_status().json()["total"]

        for name in ("short", "dialogue", "silence", "long"):
            path = samples / (name + ".wav")
            audio = path.read_bytes()
            assert hashlib.sha256(audio).hexdigest() == manifest[name]["sha256"]
            fields = dict(language="en", with_words=True, diarize=True, with_punc=True)
            files = {"file": (path.name, audio, "audio/wav")}
            before = count()
            sync = http.post("/v2/asr/sync", files=files, data=fields).raise_for_status().json()
            assert count() == before
            task = http.post("/v2/asr", files=files, data=fields).raise_for_status().json()
            deadline = time.monotonic() + 180
            while task.get("status") not in ("completed", "failed", "cancelled"):
                assert time.monotonic() < deadline
                time.sleep(0.1)
                task = http.get("/v2/tasks/" + task["task_id"]).raise_for_status().json()
            assert task["status"] == "completed" and count() == before + 1
            direct = service.transcribe(path, **fields)
            tid = service.submit(path, **fields)
            queued = service.tasks.wait_done(tid, timeout=180)
            assert queued and queued["status"] == "completed"
            assert path.read_bytes() == audio
            hashes = {key: digest(result) for key, result in (
                ("http_sync", sync), ("http_task", task["result"]),
                ("python_direct", direct), ("python_task", queued["result"]))}
            segments = sync["segments"]
            assert sync["warnings"] == ["with_punc"]
            if name == "silence":
                assert not segments and not sync["full_text"]
            else:
                assert sync["full_text"] and segments
                assert all(seg.get("words") and seg.get("speaker") for seg in segments)
            evidence["samples"][name] = {
                "input_sha256": manifest[name]["sha256"], "request": fields,
                "result_sha256": hashes, "http_task_deltas": [0, 1],
                "speakers": sync.get("speakers"),
                "segments": len(segments), "words": sum(len(s["words"]) for s in segments),
                "warnings": sync["warnings"], "text": sync["full_text"],
            }
            output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
            print(name, hashes, flush=True)
            assert sync == task["result"] == direct == queued["result"], name
            assert sync == original[name], f"{name} differs from 20907e2"


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
