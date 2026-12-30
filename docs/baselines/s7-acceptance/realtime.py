"""S7 实时验收。复用 S4 的 WebSocket 会话和样本，按本次连接记录证据。"""
import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import time
from functools import partial
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

BASELINES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASELINES / name) for name in ("s4-realtime", "s4-upstream")]
import matrix
import streaming


class CheckFailed(ValueError):
    """只使用探针定义的固定判据，不包含服务端原文。"""


def audio(kind, directory, prepare=False):
    clips = []
    for i, line in enumerate(matrix.TEXTS if kind == "sentence" else streaming.LINES):
        path = directory / f"{kind}-{i}.pcm" if directory else None
        if path and not prepare:
            pcm = path.read_bytes()
        elif kind == "sentence":
            pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                f"flite=text={line}", "-ar", "16000", "-ac", "1", "-f", "s16le", "-"])
        else:
            pcm = streaming.synthesize(line)
        if prepare:
            path.write_bytes(pcm)
        clips.append(pcm)
    return clips


def summarize(row, incremental):
    """保留 S4 原始事件。按实际送出的语句计数，冷启首句失败时不会发第二句。"""
    protocol = row["protocol"]
    ids, matches, first, ends, finals, revisions = [], [], [], [], [], []
    previous, partial_before_abort = "", False
    keywords = [("train", "noon"), ("station", "bag")] if incremental else matrix.KEYWORDS
    for event in row["events"]:
        kind = event.get("kind")
        if kind == "utterance.start":
            first.append(None)
            previous = ""
            revisions.append(0)
        if kind == "utterance.end":
            ends.append(event)
        if kind == "client.abort":
            partial_before_abort = bool(previous)
        msg = event.get("event", {})
        sentence = msg.get("payload", {}).get("output", {}).get("sentence", {})
        typ = msg.get("type", "")
        if not isinstance(typ, str):
            raise CheckFailed("事件类型无效")
        is_partial = typ == "partial" or typ.endswith((".delta", ".input_audio_transcription.text")) or sentence.get("sentence_end") is False
        is_final = typ == "final" or typ.endswith(".completed") or sentence.get("sentence_end") is True
        if not is_partial and not is_final:
            continue
        if protocol == "openai":
            text = msg.get("delta" if is_partial else "transcript")
        elif protocol == "qwen":
            text = msg["text"] + msg["stash"] if is_partial else msg.get("transcript")
        else:
            text = (sentence if protocol == "dashscope" else msg).get("text")
        if not isinstance(text, str):
            raise CheckFailed("实时结果文本字段无效")
        if is_partial:
            if not incremental:
                raise CheckFailed("整句模式出现 partial")
            if text.strip():
                if first:
                    first[-1] = first[-1] or event
                    if previous and not text.startswith(previous) and protocol != "openai":
                        revisions[-1] += 1
                previous = text
            continue
        identifier = msg.get("seg_id", msg.get("item_id", sentence.get("sentence_id")))
        if type(identifier) not in (str, int) or identifier == "":
            raise CheckFailed("final ID 无效")
        ids.append(identifier)
        finals.append(event["ms"])
        matches.append(next((i for i, words in enumerate(keywords)
                             if all(word in text.lower() for word in words)), None))
    if incremental:
        row["end_to_final_ms"] = [ms - end["ms"] for ms, end in zip(finals, ends)]
    expected = len(first) if incremental else (2 if row["case"] in ("two", "slow") else 1)
    offsets = [p["ms"] - e["ms"] if p else None for p, e in zip(first, ends)]
    known = [i for i in matches if i is not None]
    row.update(final_ids=ids, expected_finals=expected,
               missing_finals=len(set(range(expected)) - set(known)),
               duplicate_finals=max(len(ids) - len(set(ids)), len(known) - len(set(known))),
               partial_minus_end_ms=offsets if incremental else None,
               revisions=revisions if incremental and protocol != "openai" else None)
    if matches != list(range(expected)) or row["duplicate_finals"]:
        raise CheckFailed("final 内容、数量、顺序或 ID 错误")
    if len(row["end_to_final_ms"]) != expected or any(ms < 0 for ms in row["end_to_final_ms"]):
        raise CheckFailed("final 早于对应句末或缺少延迟数据")
    if len(ends) != len(first) or any(not p or p["audio_ms"] >= e["audio_ms"] or p["ms"] >= e["ms"]
                                      for p, e in zip(first, ends)):
        raise CheckFailed("缺少尾音送出前的非空 partial")
    if incremental and row["case"] == "disconnect":
        if not partial_before_abort:
            raise CheckFailed("中断前未收到非空 partial")
    elif incremental and expected != 2:
        raise CheckFailed("增量用例未完整发送两句")


async def sentence(args, row, clips):
    case = row["case"]
    phases = {"disconnect": ("abort", "disconnect"), "cancel": ("abort_slow", "recover_slow")}
    marker = args.marker if case in ("slow", "cancel") else None
    if marker:
        offset = args.proxy_log.stat().st_size
        marker.touch(exist_ok=False)
    try:
        for phase in phases.get(case, (case,)):
            deadline = time.monotonic() + 5
            while True:
                try:
                    await matrix.trial(args, row["protocol"], phase, clips, row)
                    break
                except InvalidStatus as exc:
                    if exc.response.status_code != 403 or time.monotonic() >= deadline:
                        raise
                    row["handshake_403_count"] += 1
                    await asyncio.sleep(0.1)
            if phase == "abort_slow":
                marker.unlink()
    finally:
        row.pop("_aborted", None)
        if marker:
            marker.unlink(missing_ok=True)
    if marker:
        with args.proxy_log.open("rb") as log:
            log.seek(offset)
            row["proxy"] = [json.loads(line) for line in log]
        count = sum(e["delay_ms"] == 2000 and e["path"].endswith("/audio/transcriptions")
                    for e in row["proxy"])
        if count != (2 if case == "slow" else 1):
            raise CheckFailed("缺少代理延迟证据")
        if case == "cancel":
            row["old_response_ms"] = row["proxy"][0]["at"] - row["abort_unix_ms"]
            if not 0 < row["reconnect_ms"] < row["old_response_ms"] <= 2100:
                raise CheckFailed("未在旧响应延迟窗口内重获槽位")


async def native(args, row, pcm, stream):
    """沿用 S6 的单槽位与能力判据。积压测试使用网关实际公布的上限。"""
    url = args.base + stream["path"]
    started = time.monotonic()
    async with streaming.connect(url, proxy=None, close_timeout=2) as ws:
        async def read():
            event = json.loads(await ws.recv())
            row["events"].append(dict(ms=round((time.monotonic() - started) * 1000), event=event))
            return event

        hello = await read()
        assert hello["type"] == "session.created" and hello["backend"] == stream["backend"]
        assert all(stream[k] == value for k, value in hello["capabilities"].items())
        assert stream["max_sessions"] == 1
        try:
            async with streaming.connect(url, proxy=None):
                raise CheckFailed("并发连接未被拒绝")
        except InvalidStatus as exc:
            row["second_handshake"] = exc.response.status_code
            assert row["second_handshake"] == 403
        if args.kind == "pressure":
            await ws.send('{"type":"start","audio_fs":16000}')
            await ws.send(pcm[:32000])
            limits = hello["limits"]
            frame = bytes(min(65536, limits["max_frame_bytes"]))
            count = limits["max_backlog_bytes"] // len(frame) + 1
            row.update(burst_frames=count, frame_bytes=len(frame))
            for _ in range(count):
                await ws.send(frame)
        else:
            assert not stream["word_timestamps"] and not stream["speaker_labels"]
            await ws.send('{"type":"start","audio_fs":16000,"with_words":true,"diarize":true}')
            for pos in range(0, len(pcm), 3200):
                await ws.send(pcm[pos:pos+3200])
        await ws.send('{"type":"stop"}')
        while (await read())["type"] != "session.closed":
            pass
        await ws.wait_closed()
        assert ws.close_code == 1000
    messages = [e["event"] for e in row["events"]]
    errors = [m for m in messages if m["type"] == "error"]
    expected = ("backlog_overflow", True) if args.kind == "pressure" else ("params_ignored", False)
    if [(m["code"], m["fatal"]) for m in errors] != [expected]:
        raise CheckFailed(f"预期恰好一条 {expected[0]}")
    if args.kind == "auxiliary":
        assert all(errors[0]["message"].count(key) == 1 for key in ("with_words", "diarize"))
        final, = [m for m in messages if m["type"] == "final"]
        assert "train" in final["text"].lower() and not final.get("words") and not final.get("speaker")


async def main(args):
    token = os.getenv("ASR_API_KEY")
    headers = {"Authorization": "Bearer " + token} if token else {}
    streaming.connect = partial(connect, additional_headers=headers)
    request = Request("http" + args.base[2:] + "/v2/capabilities", headers=headers)
    with build_opener(ProxyHandler({})).open(request, timeout=8) as response:
        caps = json.load(response)
    stream = caps["stream"]
    incremental = stream["partial_results"]
    assert stream["enabled"]
    args.mode = caps["mode"]
    expected_backend = {"standard": "vad-offline", "vllm": "vllm-native",
                        "remote": "remote-qwen-streaming" if incremental else "vad-offline"}
    assert stream["backend"] == expected_backend[args.mode]
    assert stream["language_hint"] == (stream["backend"] != "remote-qwen-streaming")
    assert caps["compat"]["realtime_protocols"] == ["openai", "paraformer", "qwen"]
    if args.kind != "auxiliary":
        assert incremental == (args.kind != "sentence"), "运行模式与网关不符"
    clips = audio("incremental" if incremental else "sentence", args.audio_dir)
    evidence = dict(kind=args.kind, location=args.location, state=args.state, stream=stream,
                    audio=[dict(seconds=len(pcm)/32000, pcm_sha256=hashlib.sha256(pcm).hexdigest())
                           for pcm in clips], sessions=[])
    cases = {"sentence": ["two", "stop", "disconnect"], "incremental": ["two_tail", "slow_input",
             "disconnect", "reconnect"], "pressure": ["pressure", "reconnect"], "auxiliary": ["auxiliary"]}
    if args.marker:
        cases["sentence"] += ["slow", "cancel"]
    for protocol in [args.protocol] if args.protocol else matrix.PATHS:
        for case in cases[args.kind][:1 if args.state == "cold" else None]:
            row = dict(protocol=protocol, case=case, started_unix=time.time(), events=[],
                       handshake_403_count=0, end_to_final_ms=[])
            evidence["sessions"].append(row)
            failure = None
            try:
                async with asyncio.timeout(60):
                    if case in ("pressure", "auxiliary"):
                        await native(args, row, clips[0], stream)
                    elif incremental:
                        await streaming.session(args.base, protocol, case, clips, row)
                        if case == "reconnect" and args.kind == "incremental":
                            previous = evidence["sessions"][-2]["events"]
                            abort = next(e for e in previous if e["kind"] == "client.abort")
                            opened = next(e for e in row["events"] if e["kind"] == "handshake.ok")
                            row["reconnect_ms"] = opened["unix_ms"] - abort["unix_ms"]
                    else:
                        await sentence(args, row, clips)
            except Exception as exc:
                failure = exc
            for event in row["events"]:
                msg = event.get("event", {})
                if not isinstance(msg, dict):
                    event.pop("event")
                    failure = failure or CheckFailed("事件结构无效")
                    continue
                header = msg.get("header")
                if (event.get("kind") in ("error", "task-failed") or msg.get("type") == "error"
                        or "error" in msg or isinstance(header, dict) and header.get("event") == "task-failed"):
                    event["event"] = {"type": "error"}
                    if not failure and case in ("auxiliary", "pressure") and msg.get("type") == "error":
                        event["event"].update(code=msg["code"], fatal=msg["fatal"])
                        if case == "auxiliary":
                            event["event"]["ignored"] = ["with_words", "diarize"]
                    else:
                        failure = failure or CheckFailed("收到非预期错误事件")
            if case not in ("pressure", "auxiliary"):
                if incremental:
                    row["handshake_403_count"] = sum(e.get("kind") == "handshake.403" for e in row["events"])
                try:
                    summarize(row, incremental)
                except Exception as exc:
                    if not failure or isinstance(failure, AssertionError):
                        failure = exc
            if failure:
                if "expected_finals" not in row:  # 未完成字段校验，不归档原始消息。
                    for event in row["events"]:
                        event.pop("event", None)
                row["error_type"] = type(failure).__name__
                if isinstance(failure, InvalidStatus):
                    row.update(error="WebSocket 握手失败", http_status=failure.response.status_code)
                elif isinstance(failure, CheckFailed):
                    row["error"] = str(failure)
                else:
                    row["error"] = "会话超时" if isinstance(failure, TimeoutError) else "会话检查失败"
            row["passed"] = failure is None
            args.out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
            print(protocol, case, row["passed"], row.get("partial_minus_end_ms"),
                  row["end_to_final_ms"], row.get("error", ""), flush=True)
    return all(row["passed"] for row in evidence["sessions"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("prepare", "sentence", "incremental", "pressure", "auxiliary"))
    parser.add_argument("--base")
    parser.add_argument("--location", choices=("local", "cross"))
    parser.add_argument("--state", choices=("cold", "warm"), default="warm")
    parser.add_argument("--protocol", choices=matrix.PATHS)
    parser.add_argument("--audio-dir", type=Path)
    parser.add_argument("--marker", type=Path)
    parser.add_argument("--proxy-log", type=Path)
    parser.add_argument("--slow-base")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.kind == "prepare":
        if not args.audio_dir:
            parser.error("prepare 需要 --audio-dir")
        args.audio_dir.mkdir(parents=True, exist_ok=True)
        for kind in ("sentence", "incremental"):
            audio(kind, args.audio_dir, prepare=True)
        raise SystemExit(0)
    if not (args.base and args.out and args.location):
        parser.error("实测需要 --base、--out 和 --location")
    if args.kind in ("pressure", "auxiliary"):
        if args.protocol not in (None, "native") or args.state != "warm":
            parser.error("pressure 和 auxiliary 仅用于预热后的原生协议")
        args.protocol = "native"
    if args.state == "cold" and not args.protocol:
        parser.error("每次重启只可测一个冷启动协议，请指定 --protocol")
    if args.marker or args.proxy_log or args.slow_base:
        if not (args.marker and args.proxy_log and args.kind == "sentence" and args.state == "warm"):
            parser.error("慢上游要求 sentence --state warm，并同时指定 --marker、--proxy-log")
    args.base = args.base.rstrip("/")
    args.slow_base = (args.slow_base or args.base).rstrip("/")
    raise SystemExit(0 if asyncio.run(main(args)) else 1)
