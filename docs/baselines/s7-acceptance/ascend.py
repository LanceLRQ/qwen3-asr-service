"""S7-02 专用环境协议勘验。只记录脱敏观测，硬件及版本由双方另行确认。"""
import argparse
import asyncio
import hashlib
import io
import json
import os
import sys
import time
import wave
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx
from websockets.asyncio.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "asr-service"))
from app.engines.asr_result import from_qwen_text
from app.engines.forced_alignment import valid_words


@contextmanager
def check(rows, name):
    row = rows[name] = {"passed": False}
    try:
        yield row
    except Exception as exc:
        # 单项响应异常不阻断其余比较。异常文本可能携带地址、请求头或正文。
        row.update(passed=False, error_type=type(exc).__name__)
    print(name, row["passed"], row.get("http", ""), row.get("error_type", ""), flush=True)


def body(response, row):
    row["http"] = response.status_code
    return response.raise_for_status().json()


def transcript(row, text):
    text = text.strip()
    row.update(chars=len(text), text_sha256=hashlib.sha256(text.encode()).hexdigest(),
               embedded_markers=text.count("<asr_text>"),
               has_han=any("\u3400" <= c <= "\u9fff" for c in text))
    return row["has_han"] and "[识别失败]" not in text


def direct(client, args, samples, rows):
    aliases = set()
    with check(rows, "models") as row:
        data = body(client.get("/models"), row)["data"]
        aliases = {entry["id"] for entry in data}
        row.update(count=len(data), passed=args.model in aliases)

    def post(name, model, language=None, headers=None):
        data = {"model": model}
        if language:
            data["language"] = language
        return client.post("/audio/transcriptions", files={"file": (name + ".wav", samples[name], "audio/wav")},
                           data=data, headers=headers)

    for name in samples:
        for language in ((None, "zh") if name == "short" else ("zh",)):
            with check(rows, f"direct_{name}_{language or 'auto'}") as row:
                payload = body(post(name, args.model, language), row)
                row.update(has_words=bool(payload.get("words")), has_segments=bool(payload.get("segments")))
                parsed = from_qwen_text(payload["text"], None)
                row["qwen_prefix"] = "<asr_text>" in payload["text"]
                row["passed"] = transcript(row, parsed.text)
    if args.negative:
        positive = rows["direct_short_auto"]["passed"]
        for name, expected in (("unknown_model", (400, 404, 422)), ("wrong_key", (401, 403))):
            with check(rows, name) as row:
                if name == "unknown_model":
                    alias = "s7-nonexistent-model"
                    if alias in aliases or alias == args.model:
                        raise ValueError
                    response = post("short", alias)
                else:
                    response = post("short", args.model, headers={"Authorization": "Bearer s7-invalid-key"})
                row.update(http=response.status_code, accepted=response.is_success,
                           passed=positive and response.status_code in expected)
                if response.is_success:
                    text = from_qwen_text(response.json()["text"], None).text
                    row["returned_transcript"] = transcript(row, text)
                    row["matches_control"] = row["text_sha256"] == rows["direct_short_auto"].get("text_sha256")


def offline(client, row, wav, queued, failure):
    response = client.post("/v2/asr" if queued else "/v2/asr/sync",
                           files={"file": ("sample.wav", wav, "audio/wav")},
                           data=dict(language="zh", with_words=True, diarize=True, max_segment=5))
    if failure and not queued:
        row.update(http=response.status_code,
                   passed=response.status_code == 502 and response.json() == {"detail": "远端转写服务请求失败"})
        return
    result = body(response, row)
    if queued:
        task_id = result["task_id"]
        deadline = time.monotonic() + 300
        progress = row["progress"] = []
        while time.monotonic() < deadline:
            task = body(client.get("/v2/tasks/" + task_id, timeout=10), row)
            if task["task_id"] != task_id:
                raise ValueError
            value = float(task["progress"])
            if not 0 <= value <= 1:
                raise ValueError
            if not progress or progress[-1] != value:
                progress.append(value)
            if task["status"] not in ("pending", "processing"):
                break
            time.sleep(0.1)
        else:
            raise TimeoutError
        row["terminal"] = task["status"] if task["status"] in ("completed", "failed", "cancelled") else "other"
        result = task["result"]
        if failure:
            expected = ("远端 ASR 返回 HTTP 401", "远端 ASR 返回 HTTP 403") if failure == "auth" else (
                "远端 ASR 连接失败", "远端 ASR 请求超时")
            row["passed"] = row["terminal"] == "failed" and result is None and task["error"] in expected
            return
        if row["terminal"] != "completed":
            return

    segments = result["segments"]
    warnings = result.get("warnings", [])
    speakers = result.get("speakers", [])
    row.update(segments=len(segments), words=sum(len(s.get("words", [])) for s in segments),
               speakers=len(speakers), warnings=[k for k in ("with_words", "diarize") if k in warnings])
    row["aligned"] = bool(segments) and "with_words" not in warnings and all(
        valid_words(s["text"], s.get("words"), s["start"], s["end"]) for s in segments)
    row["labeled"] = bool(speakers and segments) and "diarize" not in warnings and all(
        s.get("speaker") in speakers for s in segments)
    row["passed"] = bool(segments) and transcript(row, result["full_text"]) and not row["embedded_markers"]


async def sentence(url, headers, pcm, row):
    async with asyncio.timeout(120), connect("ws" + url[4:] + "/v2/asr/stream",
                                             additional_headers=headers, proxy=None) as ws:
        hello = json.loads(await ws.recv())
        if not (hello["type"] == "session.created" and hello["mode"] == "remote"
                and hello["backend"] == "vad-offline" and hello["capabilities"]["partial_results"] is False):
            return
        await ws.send('{"type":"start","audio_fs":16000,"language":"zh","with_words":false,"diarize":false}')
        for pos in range(0, len(pcm), 3200):
            await ws.send(pcm[pos:pos + 3200])
            await asyncio.sleep(0.1)
        await ws.send('{"type":"stop"}')
        row.update(finals=0, partials=0, errors=0)
        valid = False
        while True:
            event = json.loads(await ws.recv())
            kind = event["type"]
            if kind == "session.closed":
                break
            if kind == "final":
                row["finals"] += 1
                valid = transcript(row, event["text"]) and not row["embedded_markers"]
            if kind == "partial":
                row["partials"] += 1
            if kind == "error":
                row["errors"] += 1
        await ws.wait_closed()
        row["passed"] = (event["reason"] == "end" and ws.close_code == 1000 and row["finals"] == 1
                         and valid and not row["partials"] and not row["errors"])


def gateway(client, args, samples, pcm, rows):
    features = {}
    with check(rows, "cpu_gateway") as row:
        health = body(client.get("/v2/health"), row)
        row["passed"] = health["status"] == "ready" and health["mode"] == "remote" and health["device"] == "cpu"
        features = health["capabilities"]["features"]
    with check(rows, "sync_short") as row:
        offline(client, row, samples["short"], False, args.failure)
    with check(rows, "async_short" if args.failure else "async_long") as row:
        offline(client, row, samples["short" if args.failure else "long"], True, args.failure)
    if args.failure:
        return
    with check(rows, "multiple_chunks") as row:
        # 只有离线块转写阶段的中间进度落在此开区间。最终句数经过重新分句。
        task = rows["async_long"]
        row["passed"] = task["passed"] and any(0.1 < p < 0.9 for p in task["progress"])
    with check(rows, "local_alignment") as row:
        words = features["word_timestamps"]
        row["passed"] = (words["native"] is None and words["auxiliary"] == "aligner"
                         and all(rows[k]["passed"] and not rows[k]["has_words"] and not rows[k]["has_segments"]
                                 for k in ("direct_short_zh", "direct_long_zh"))
                         and all(rows[k].get("aligned") for k in ("sync_short", "async_long")))
    with check(rows, "local_speakers") as row:
        row["passed"] = (features["speaker_labels"]["auxiliary"] == "speaker"
                         and all(rows[k].get("labeled") for k in ("sync_short", "async_long")))
    with check(rows, "realtime_sentence") as row:
        asyncio.run(sentence(args.gateway, {"Authorization": client.headers["Authorization"]}, pcm, row))
    for path, sample in (("sync_short", "short"), ("async_long", "long"), ("realtime_sentence", "short")):
        direct_row = rows[f"direct_{sample}_zh"]
        if direct_row["passed"] and rows[path]["passed"]:
            rows[path]["matches_direct_zh"] = direct_row["text_sha256"] == rows[path]["text_sha256"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized", action="store_true", required=True, help="确认已获专用环境及样本授权")
    parser.add_argument("--gateway", default="http://127.0.0.1:18785")
    parser.add_argument("--model", default="qwen3-asr")
    parser.add_argument("--short", type=Path, required=True)
    parser.add_argument("--long", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--negative", action="store_true", help="获额外许可后各验证一次未知模型、固定错误密钥")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--direct-only", action="store_true")
    mode.add_argument("--failure", choices=("auth", "disconnect"), help="仅回放外部已注入故障的网关")
    args = parser.parse_args()
    if args.failure and args.negative:
        parser.error("故障模式不发直连请求，请去掉 --negative")
    if not (args.failure or args.direct_only or args.long):
        parser.error("完整回放需要 --long")
    upstream = os.getenv("ASR_REMOTE_BASE_URL", "").rstrip("/")
    args.gateway = args.gateway.rstrip("/")
    if not args.failure and not upstream.endswith("/v1"):
        parser.error("ASR_REMOTE_BASE_URL 需包含 /v1")
    samples, rows = {}, {}
    report = dict(ascend="待联调", failure=args.failure, direct_only=args.direct_only, negative=args.negative,
                  samples={}, checks=rows)
    for name, path in (("short", args.short), ("long", args.long if not args.failure else None)):
        if path is None:
            continue
        if path.resolve() == args.out.resolve():
            parser.error("输出路径不能与样本相同")
        try:
            wav = samples[name] = path.read_bytes()
            with wave.open(io.BytesIO(wav)) as audio:
                if audio.getparams()[:3] != (1, 2, 16000) or not audio.getnframes():
                    parser.error("请使用 16 kHz 单声道 PCM16 WAV")
                if name == "short":
                    pcm = audio.readframes(audio.getnframes())
                report["samples"][name] = dict(sha256=hashlib.sha256(wav).hexdigest(),
                                               seconds=audio.getnframes() / 16000)
        except (OSError, wave.Error, EOFError):
            parser.error(f"无法读取 --{name} WAV")

    def client(url, variable):
        try:
            parsed = httpx.URL(url)
        except httpx.InvalidURL:
            parser.error("无效的服务地址")
        if (not parsed.host or parsed.scheme not in ("http", "https") or parsed.userinfo
                or parsed.query or parsed.fragment):
            parser.error("请提供不含凭据、查询参数和片段的 HTTP(S) 地址")
        key = os.getenv(variable)
        if not key or key == "s7-invalid-key":
            parser.error(f"请提供有效的 {variable}")
        return httpx.Client(base_url=url, headers={"Authorization": "Bearer " + key}, timeout=180, trust_env=False)

    with ExitStack() as stack:
        remote = None if args.failure else stack.enter_context(client(upstream, "ASR_REMOTE_API_KEY"))
        local = None if args.direct_only else stack.enter_context(client(args.gateway, "ASR_API_KEY"))
        output = stack.enter_context(args.out.open("w", encoding="utf-8"))
        if remote:
            direct(remote, args, samples, rows)
        if local:
            gateway(local, args, samples, pcm, rows)
        output.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return all(row["passed"] for row in rows.values())


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
