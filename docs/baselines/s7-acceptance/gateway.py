"""CPU 网关的受控故障与四种装配。参数依次为场景、音频目录和 JSON 路径。"""
import json
import os
from pathlib import Path
import sys
import time

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "asr-service"))


def client():
    key = os.environ["ASR_API_KEY"]
    return httpx.Client(base_url=os.getenv("GATEWAY", "http://127.0.0.1:18785"),
                        headers={"Authorization": "Bearer " + key}, timeout=600, trust_env=False)


def transcribe(http, path, *, sync=False, failure=None, **params):
    route = "/v2/asr/sync" if sync else "/v2/asr"
    response = http.post(route, files={"file": (path.name, path.read_bytes(), "audio/wav")}, data=params)
    if sync and failure:
        assert response.status_code == 502 and response.json() == {"detail": "远端转写服务请求失败"}
        return {"status": response.status_code, **response.json()}
    task = response.raise_for_status().json()
    if sync:
        return task
    deadline = time.monotonic() + 600
    while task.get("status", "pending") in ("pending", "processing"):
        assert time.monotonic() < deadline
        time.sleep(0.1)
        task = http.get("/v2/tasks/" + task["task_id"]).raise_for_status().json()
    if failure:
        assert task["status"] == "failed" and task["error"] == failure
        return {"status": task["status"], "error": task["error"]}
    assert task["status"] == "completed", task["status"]
    return task["result"]


def check(http, mode, audio):
    failure = {"auth": "远端 ASR 返回 HTTP 401", "disconnect": "远端 ASR 连接失败"}.get(mode)
    if failure:
        return {api: transcribe(http, audio / "short.wav", sync=api == "sync", failure=failure)
                for api in ("sync", "async")}
    from app.engines.forced_alignment import valid_words

    assert mode in ("missing", "plain", "align", "speaker", "both", "local")
    health = http.get("/v2/health").raise_for_status().json()
    caps = http.get("/v2/capabilities").raise_for_status().json()
    assert health["capabilities"] == caps
    align, speaker = mode in ("align", "both"), mode in ("speaker", "both")
    assert caps["word_timestamps"] == align and caps["speaker_labels"] == speaker
    if mode != "local":
        assert not caps["stream"]["word_timestamps"] and not caps["stream"]["speaker_labels"]
        assert bool(caps["features"]["word_timestamps"]["auxiliary"]) == align
        assert bool(caps["features"]["speaker_labels"]["auxiliary"]) == speaker
    record = {"features": caps["features"], "stream": caps["stream"]["features"]}
    expected = sorted(k for k, v in (("with_words", align), ("diarize", speaker)) if not v)
    for sync, name in [(True, "short"), (False, "dialogue")]:
        result = transcribe(http, audio / f"{name}.wav", sync=sync, language="en",
                             with_words=True, diarize=True)
        segments = result["segments"]
        assert result["full_text"].strip() and segments
        if not sync and mode not in ("missing", "local"):
            assert len(segments) > 1 and "station" in result["full_text"].lower()
        assert sorted(result.get("warnings", [])) == expected, result.get("warnings")
        for seg in segments:
            assert bool(seg.get("words")) == align
            assert bool(seg.get("speaker")) == speaker
            if align:
                assert valid_words(seg["text"], seg["words"], seg["start"], seg["end"])
        record["sync" if sync else "async"] = dict(text=result["full_text"], segments=len(segments),
            words=sum(len(s.get("words", [])) for s in segments),
            labels=[s.get("speaker") for s in segments], warnings=result.get("warnings", []))
    return record


if __name__ == "__main__":
    mode, audio, output = sys.argv[1:]
    with client() as http:
        result = check(http, mode, Path(audio))
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(mode, "OK")
