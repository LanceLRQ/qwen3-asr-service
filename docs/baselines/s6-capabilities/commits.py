"""同一 OpenAI 连接连续两次提交，两句中间没有静音帧。"""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys

from websockets.asyncio.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "s4-upstream"))
from streaming import LINES, synthesize


async def main():
    token = os.getenv("ASR_API_KEY")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with connect("ws://127.0.0.1:18785/compat/openai/v1/realtime",
                       additional_headers=headers, proxy=None) as ws:
        assert json.loads(await ws.recv())["type"] == "session.created"
        await ws.send(json.dumps({"type": "session.update", "session": {"audio": {
            "input": {"format": {"type": "audio/pcm", "rate": 16000}}}}}))
        assert json.loads(await ws.recv())["type"] == "session.updated"
        for i, line in enumerate(LINES):
            pcm = synthesize(line)
            for pos in range(0, len(pcm), 3200):
                await ws.send(json.dumps({"type": "input_audio_buffer.append",
                                          "audio": base64.b64encode(pcm[pos:pos + 3200]).decode()}))
            await ws.send('{"type": "input_audio_buffer.commit"}')
            async with asyncio.timeout(10):
                while True:
                    event = json.loads(await ws.recv())
                    item = event["item"]["id"] if event["type"] == "conversation.item.created" else event["item_id"]
                    assert item == f"item_{i}"
                    if event["type"].endswith(".completed"):
                        print(i, event["transcript"], flush=True)
                        assert ("noon" if not i else "bag") in event["transcript"].lower()
                        break
        try:
            await asyncio.wait_for(ws.recv(), timeout=0.5)
        except TimeoutError:
            return
        raise AssertionError("unexpected duplicate event")


if __name__ == "__main__":
    asyncio.run(main())
