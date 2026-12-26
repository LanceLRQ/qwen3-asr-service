"""S3 六种装配与 S5 四入口。参数为组合名、S1 音频目录和结果文件。"""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import httpx

from app.engines.forced_alignment import valid_words
from app.runtime.energy_vad import EnergyVAD


BASE = Path(__file__).resolve().parents[1]
S1 = BASE / "s1-standard-gpu"
S5 = BASE / "s5-offline"


def digest(result):
    data = json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def capture(http, name, folder, output, service=None):
    control = json.loads((BASE / "s3-offline/metrics.json").read_text())[name]
    manifest = json.loads((S1 / "samples.json").read_text())
    caps = http.get("/v2/capabilities").raise_for_status().json()
    health = http.get("/v2/health").raise_for_status().json()
    assert health["capabilities"] == caps
    for k in ("word_timestamps", "speaker_labels"):
        assert caps[k] == control[k]
        assert bool(caps["features"][k]["native"] or caps["features"][k]["auxiliary"]) == caps[k]
    if name.startswith("remote"):
        assert not caps["stream"]["word_timestamps"] and not caps["stream"]["speaker_labels"]
        assert caps["features"]["word_timestamps"]["native"] is None
    if service:
        assert all(caps[k] == v for k, v in service.capabilities.items())
        previous = json.loads((S5 / "async-20907e2.json").read_text())

    record = {"configuration": name, "features": caps["features"],
              "stream": caps["stream"]["features"], "samples": {}}
    fields = dict(language="en", with_words=True, diarize=True)
    if service:
        fields["with_punc"] = True

    def count():
        return http.get("/v2/tasks").raise_for_status().json()["total"]

    def request(files, options, sync=False):
        endpoint = "/v2/asr/sync" if sync else "/v2/asr"
        task = http.post(endpoint, files=files, data=options).raise_for_status().json()
        if sync:
            return task
        deadline = time.monotonic() + 180
        while task.get("status") not in ("completed", "failed", "cancelled"):
            assert time.monotonic() < deadline
            time.sleep(0.1)
            task = http.get("/v2/tasks/" + task["task_id"]).raise_for_status().json()
        assert task["status"] == "completed", task["status"]
        return task["result"]

    for sample in ("short", "dialogue", "silence", "noise", "long"):
        path = folder / (sample + ".wav")
        audio = path.read_bytes()
        assert hashlib.sha256(audio).hexdigest() == manifest[sample]["sha256"]
        files = {"file": (path.name, audio, "audio/wav")}
        if sample == "short":
            disabled = request(files, dict(language="en", with_words=False, diarize=False))
            assert disabled["segments"] and not disabled.get("warnings")
            assert all("words" not in seg and "speaker" not in seg for seg in disabled["segments"])
        before = count()
        result = request(files, fields)
        assert count() == before + 1
        segments = result["segments"]
        words = sum(len(s.get("words", [])) for s in segments)
        warnings = result.get("warnings", [])
        item = {"segments": len(segments), "words": words, "warnings": warnings,
                "speakers": result.get("speakers", []),
                "text_sha256": hashlib.sha256(result["full_text"].encode()).hexdigest()}
        # 单次能力是否满足要看语音覆盖，不能只依赖全局装配。S1 的能量 VAD 使用默认阈值。
        gaps = []
        if name == "vllm" and segments:
            spans = EnergyVAD().detect(path) or [(0, int(manifest[sample]["seconds"] * 1000))]
            for s in segments:
                a, b = s["start"], s["end"]
                if not any(min(b, end / 1000) > max(a, start / 1000) for start, end in spans):
                    gaps.append([a, b])
            if gaps:
                item["no_speaker_overlap_s"] = gaps
        if caps["speaker_labels"]:
            assert [[s["start"], s["end"]] for s in segments if not s.get("speaker")] == gaps
        record["samples"][sample] = item
        if service and sample in previous:
            direct = service.transcribe(path, **fields)
            tid = service.submit(path, **fields)
            queued = service.tasks.wait_done(tid, timeout=180)
            assert queued and queued["status"] == "completed"
            sync = request(files, fields, sync=True)
            assert count() == before + 1 and path.read_bytes() == audio
            item["entry_sha256"] = {key: digest(value) for key, value in (
                ("http_sync", sync), ("http_task", result),
                ("python_direct", direct), ("python_task", queued["result"]))}
            assert sync == result == direct == queued["result"], sample
            expected = previous[sample]
            assert expected.pop("warnings") == ["with_punc"]
            assert result == expected, sample
        if sample in control["samples"]:
            old = control["samples"][sample]
            item["s3_delta"] = {k: item[k] - old[k] for k in ("segments", "words")}
        print(sample, item, flush=True)
        output.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        if sample in ("short", "dialogue", "long"):
            assert segments and result["full_text"]
        if segments:
            expected_warnings = []
            if not caps["word_timestamps"]:
                expected_warnings.append("with_words")
            if not caps["speaker_labels"] or any(b > a for a, b in gaps):
                expected_warnings.append("diarize")
            assert sorted(warnings) == sorted(expected_warnings)
            assert all(bool(s.get("words")) == caps["word_timestamps"] for s in segments)
            assert any(s.get("speaker") for s in segments) == caps["speaker_labels"]
        else:
            assert not warnings
        for s in segments:
            assert 0 <= s["start"] <= s["end"] <= manifest[sample]["seconds"] + 0.001
            if s.get("words"):
                assert valid_words(s["text"], s["words"], s["start"], s["end"])
    assert caps == http.get("/v2/capabilities").raise_for_status().json()


if __name__ == "__main__":
    name, samples, out = sys.argv[1:]
    key = os.getenv("ASR_API_KEY")
    headers = {"Authorization": "Bearer " + key} if key else {}
    with httpx.Client(base_url="http://127.0.0.1:18785", headers=headers, timeout=180, trust_env=False) as client:
        if name == "standard":
            from app.offline import open_offline
            with open_offline(["--config", str(S1 / "config.yaml")]) as service:
                capture(client, name, Path(samples), Path(out), service)
        else:
            capture(client, name, Path(samples), Path(out))
