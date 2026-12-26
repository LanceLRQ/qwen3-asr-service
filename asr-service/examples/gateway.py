"""调用运行中的 CPU 网关。用 ASR_API_KEY 注入客户端凭据。"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import time
import wave

import httpx
from websockets.asyncio.client import connect


async def sentence(args, headers):
    url = "ws" + args.url[4:] + "/v2/asr/stream"
    with wave.open(str(args.audio)) as wav:
        if wav.getparams()[:3] != (1, 2, 16000):
            raise SystemExit("整句示例需要 16 kHz 单声道 PCM16 WAV")
        async with connect(url, additional_headers=headers, proxy=None) as ws:
            hello = json.loads(await ws.recv())
            if hello.get("backend") != "vad-offline" or hello.get("mode") != "remote":
                raise SystemExit("请连接已启用整句实时的 remote 网关")
            await ws.send(json.dumps(dict(type="start", audio_fs=16000, language=args.language)))

            async def send_audio():
                while frame := wav.readframes(1600):
                    await ws.send(frame)
                    await asyncio.sleep(len(frame) / 32000)
                await ws.send('{"type":"stop"}')

            async with asyncio.TaskGroup() as group:
                group.create_task(send_audio())
                async for message in ws:
                    event = json.loads(message)
                    if event["type"] == "error":
                        raise RuntimeError(event["code"])
                    if event["type"] == "final":
                        print(message, flush=True)
                    if event["type"] == "session.closed" and event["reason"] == "end":
                        return
                raise RuntimeError("缺少正常结束确认")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["sync", "task", "sentence"])
    parser.add_argument("audio", type=Path)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--language", default="zh")
    args = parser.parse_args()
    args.url = args.url.rstrip("/")
    key = os.getenv("ASR_API_KEY")
    headers = {"Authorization": "Bearer " + key} if key else {}
    if args.mode == "sentence":
        asyncio.run(sentence(args, headers))
        return
    route = "/v2/asr/sync" if args.mode == "sync" else "/v2/asr"
    with httpx.Client(base_url=args.url, headers=headers, timeout=310, trust_env=False) as client:
        with args.audio.open("rb") as audio:
            data = client.post(route, files={"file": audio},
                               data={"language": args.language}).raise_for_status().json()
        if args.mode == "task":
            while data.get("status", "pending") in ("pending", "processing"):
                time.sleep(0.5)
                data = client.get("/v2/tasks/" + data["task_id"]).raise_for_status().json()
            if data["status"] != "completed":
                raise SystemExit(data.get("error") or data["status"])
            data = data["result"]
        print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
