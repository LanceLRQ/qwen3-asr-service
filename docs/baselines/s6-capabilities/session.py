"""核对在线声明、同一份语音的开启/关闭结果及单会话准入。"""
import asyncio
import json
import os
from pathlib import Path
import sys
import wave

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus


async def main(path, output):
    with wave.open(path) as f:
        assert (f.getframerate(), f.getsampwidth(), f.getnchannels()) == (16000, 2, 1)
        pcm = f.readframes(f.getnframes())
    token = os.getenv("ASR_API_KEY")
    headers = {"Authorization": "Bearer " + token} if token else {}
    with httpx.Client(base_url="http://127.0.0.1:18785", headers=headers, trust_env=False) as http:
        caps = http.get("/v2/capabilities").raise_for_status().json()
        assert caps == http.get("/v2/health").raise_for_status().json()["capabilities"]
    stream = caps["stream"]
    assert caps["compat"] == dict(openai=True, dashscope=True, realtime=True,
                                  realtime_partial=stream["partial_results"],
                                  realtime_protocols=["openai", "paraformer", "qwen"])
    assert stream["language_hint"] == (stream["backend"] != "remote-qwen-streaming")
    url = "ws://127.0.0.1:18785" + stream["path"]
    evidence = {"mode": caps["mode"], "backend": stream["backend"], "limit": stream["max_sessions"]}
    for enabled in (True, False):
        async with connect(url, additional_headers=headers, proxy=None) as ws:
            hello = json.loads(await ws.recv())
            assert hello["type"] == "session.created" and hello["mode"] == caps["mode"]
            assert hello["backend"] == stream["backend"]
            assert all(stream[k] == v for k, v in hello["capabilities"].items())
            if enabled and stream["max_sessions"] == 1:
                try:
                    async with connect(url, additional_headers=headers, proxy=None):
                        raise AssertionError("unexpected second session")
                except InvalidStatus as exc:
                    assert exc.response.status_code == 403
                    evidence["second_handshake"] = exc.response.status_code
            params = dict(with_words=enabled, with_punc=enabled, diarize=enabled)
            await ws.send(json.dumps(dict(type="start", audio_fs=16000, **params)))
            for pos in range(0, len(pcm), 3200):
                await ws.send(pcm[pos:pos + 3200])
            await ws.send(json.dumps({"type": "stop"}))
            messages = []
            while (msg := json.loads(await ws.recv()))["type"] != "session.closed":
                messages.append(msg)
            await ws.wait_closed()
        final, = [m for m in messages if m["type"] == "final"]
        partial = sum(m["type"] == "partial" for m in messages)
        warnings = [m for m in messages if m["type"] == "error"]
        result = dict(partials=partial, words=len(final.get("words", [])), speaker=final.get("speaker"),
                      start=final["start"], end=final["end"], text=final["text"], warnings=warnings)
        evidence["enabled" if enabled else "disabled"] = result
        print(result, flush=True)
        Path(output).write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n")
        assert bool(partial) == stream["partial_results"]
        assert 0 <= final["start"] < final["end"] <= len(pcm) / 32 + 1
        assert "train" in final["text"].lower()
        assert bool(result["words"]) == (enabled and stream["word_timestamps"])
        assert bool(result["speaker"]) == (enabled and stream["speaker_labels"])
        ignored = [key for key, cap in (("with_words", "word_timestamps"), ("diarize", "speaker_labels"))
                   if enabled and not stream[cap]]
        if not enabled:
            ignored.append("with_punc")
        assert len(warnings) == int(bool(ignored))
        for msg in warnings:
            assert msg["code"] == "params_ignored" and not msg["fatal"]
            assert all(msg["message"].count(k) == 1 for k in ignored)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(*sys.argv[1:]), timeout=90))
