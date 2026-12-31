#!/usr/bin/env python3
"""Small, dependency-free client for the Qwen3-ASR v2 API. See references/usage_EN.md."""
import argparse
import csv
from datetime import date
from functools import cached_property
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, NamedTemporaryFile
import time
from urllib import error, parse, request
from uuid import uuid4
import wave

SINGLE_TRACK = {".wav", ".mp3", ".flac", ".aac", ".amr"}
AUDIO = SINGLE_TRACK | {".m4a", ".ogg", ".wma", ".opus"}
VIDEO = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts", ".flv"}
PRESETS = ("balanced", "live", "music")
ACTIVE = ("pending", "processing")


def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid ID")
    return value


def upload_name(path):
    return re.sub(r'[\r\n"\\]', '_', path.name)


def multipart(fields, files):
    """Stream files with a known length, including repeated 'files' parts for enrollment."""
    boundary = uuid4().hex
    parts = []
    for key, value in fields.items():
        if isinstance(value, bool):
            value = str(value).lower()
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    for field, path in files:
        parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
                      f'filename="{upload_name(path)}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode(),
                      path, b"\r\n"])
    parts.append(f"--{boundary}--\r\n".encode())

    def chunks():
        for part in parts:
            if isinstance(part, bytes):
                yield part
            else:
                with part.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        yield chunk

    size = sum(len(p) if isinstance(p, bytes) else p.stat().st_size for p in parts)
    return chunks(), {"Content-Type": "multipart/form-data; boundary=" + boundary, "Content-Length": str(size)}


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        # Never forward credentials or uploads to a different endpoint.
        return None


class Service:
    def __init__(self):
        root = os.getenv("ASR_URL", "http://127.0.0.1:8765").rstrip("/")
        url = parse.urlsplit(root)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or url.query or url.fragment):
            raise ValueError("Set ASR_URL to an HTTP(S) service root without credentials or query")
        self.url = root.removesuffix("/v2") + "/v2"
        self.key = os.getenv("ASR_API_KEY")
        if self.key and (not self.key.isascii() or not self.key.isprintable()):
            raise ValueError("Invalid ASR_API_KEY")
        self.opener = request.build_opener(NoRedirect())
        self.caps = self.call("capabilities")
        self.history = self.caps.get("task_history", {})

    def call(self, path, method="GET", *, fields=None, files=(), query=None):
        headers = {}
        data = None
        if files:
            data, headers = multipart(fields or {}, files)
        elif fields is not None:
            data = dump(fields).encode()
            headers["Content-Type"] = "application/json"
        if self.key and path not in ("health", "capabilities"):
            headers["Authorization"] = "Bearer " + self.key
        url = self.url + "/" + path
        if query:
            url += "?" + parse.urlencode(query)
        req = request.Request(url, data, headers, method=method)
        try:
            with self.opener.open(req, timeout=310 if files else 20) as response:
                value = json.load(response)
        except error.HTTPError as exc:
            # Do not copy server error bodies (filenames, keys, traces) into batch reports.
            raise ValueError(f"{method} {path}: HTTP {exc.code}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"Expected a JSON object from {path}")
        return value

    @cached_property
    def policy(self):
        return self.call("policy") if self.history.get("policy") is True else {}

    def check_upload(self, paths):
        limit = self.policy.get("max_upload_bytes")
        if limit and any(p.stat().st_size > limit for p in paths):
            raise ValueError("File exceeds max_upload_bytes")

    def tasks(self, status=None, filename=None):
        params = {"history": "true", "limit": 100}
        if status:
            params["status"] = status
        paged = self.history.get("paged") is True
        if paged:
            params["paged"] = "true"
            if filename:
                params["filename"] = filename
        else:
            print("Legacy service: filtering the available history window only.", file=sys.stderr)
        while True:
            page = self.call("tasks", query=params)
            for row in page["tasks"]:
                if not filename or filename.casefold() in (row.get("wav_name") or "").casefold():
                    yield row
            if not paged or not page.get("next_cursor"):
                return
            params["cursor"] = page["next_cursor"]

    def wait(self, task_id, seconds):
        deadline = time.monotonic() + seconds
        while True:
            task = self.call("tasks/" + identifier(task_id))
            if task["status"] not in ACTIVE or time.monotonic() >= deadline:
                return task
            time.sleep(min(2, max(0, deadline - time.monotonic())))


def speakers(api, args):
    if not api.key:
        raise ValueError("Speaker operations require ASR_API_KEY")
    action = args.action
    if action == "list":
        return api.call("speakers")
    if action in ("enroll", "add", "identify"):
        files = args.files
        if any(not p.is_file() or p.suffix.lower() not in AUDIO for p in files):
            raise ValueError("Supply supported single-speaker audio files")
        api.check_upload(files)
        if action == "enroll":
            return api.call("speakers", "POST", fields={"name": args.name, "note": args.note, "consent": True},
                            files=[("files", p) for p in files])
        path = "identify" if action == "identify" else args.id + "/templates"
        return api.call("speakers/" + path, "POST", files=[("file", files[0])])
    path = "speakers/" + args.id
    if action == "get":
        return api.call(path)
    if action == "update":
        fields = {k: v for k, v in (("name", args.name), ("note", args.note)) if v is not None}
        if not fields:
            raise ValueError("Specify --name or --note")
        return api.call(path, "PATCH", fields=fields)
    if action == "remove":
        path += f"/templates/{args.template}"
    return api.call(path, "DELETE")


def write_text(path, text):
    if path.is_file() and path.read_bytes() == text.encode():
        return
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def clock(ms, sep="."):
    seconds, millis = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{sep}{millis:03}"


def captions(cues, fmt):
    vtt = fmt == "vtt"
    lines = ["WEBVTT\n"] if vtt else []
    sep = "." if vtt else ","
    for i, (start, end, text) in enumerate(sorted(cues, key=lambda c: c[0]), 1):
        if not vtt:
            lines.append(str(i))
        lines.extend([f"{clock(start, sep)} --> {clock(end, sep)}", html.escape(text, quote=False) if vtt else text, ""])
    return "\n".join(lines) + "\n"


def event_rows(data, labels, offset=0, limit=None):
    wanted = {name.strip().casefold() for name in labels}
    rows = []
    for event in data["audio_events"]:
        if wanted and event["label"].casefold() not in wanted:
            continue
        a, b = event["start_ms"] + offset, event["end_ms"] + offset
        a, b = max(0, a), min(b, limit) if limit is not None else b
        if a < b:
            rows.append({**event, "start_ms": a, "end_ms": b})
    return sorted(rows, key=lambda row: row["start_ms"])


def event_stats(rows):
    stats = {}
    ends = {}
    for row in rows:
        for key in (row["label"], "all"):
            item = stats.setdefault(key, {"count": 0, "duration_ms": 0})
            item["count"] += 1
            previous = ends.get(key, 0)
            item["duration_ms"] += max(0, row["end_ms"] - max(previous, row["start_ms"]))
            ends[key] = max(previous, row["end_ms"])
    return stats


def word_range(words, text, start, end):
    """Only tighten the interval when the words cover the entire sentence."""
    content = "".join(w.get("text", "") for w in words)
    letters = "".join(c for c in text.casefold() if c.isalnum())
    if not letters or letters != "".join(c for c in content.casefold() if c.isalnum()):
        return None
    times = [w.get(k) for w in words for k in ("start", "end")]
    if (all(isinstance(t, (float, int)) for t in times)
            and start <= times[0] < times[-1] <= end
            and all(x <= y for x, y in zip(times, times[1:]))):
        return times[0], times[-1]
    return None


def export_result(result, folder, args, offset=0, duration=None):
    """All public transcript times are seconds. Keep one integer millisecond timeline for subtitles."""
    folder.mkdir(parents=True, exist_ok=True)
    warnings = list(result.get("warnings") or [])
    lines, notes, cues = [], [], []
    for seg in result["segments"]:
        name = seg.get("speaker_name") or seg.get("speaker")
        text = (f"{name}: " if name else "") + seg["text"]
        text = " ".join(text.splitlines()).strip()
        lines.append(text)
        a, b = seg.get("start"), seg.get("end")
        words = seg.get("words") or []
        if a is None or b is None:
            warnings.append("missing segment time")
            notes.append(text)
            continue
        if args.words is not False and words:
            interval = word_range(words, seg["text"], a, b)
            if interval:
                a, b = interval
            else:
                warnings.append("invalid or incomplete words, used segment")
        start, end = max(0, round(a * 1000) + offset), round(b * 1000) + offset
        if duration is not None and end > duration:
            end = duration
            warnings.append("clipped to media end")
        if end <= start:
            warnings.append("untimed text retained in transcript only")
            notes.append(text)
            continue
        if cues and start < cues[-1][1]:
            warnings.append("overlapping or out-of-order segments")
        notes.append(f"- [{clock(start)}] {text}")
        cues.append((start, end, text))
    if args.events or args.labels:
        if "audio_events" not in result:
            warnings.append("audio_events unavailable")
        else:
            rows = event_rows(result, args.labels, offset, duration)
            cues.extend((e["start_ms"], e["end_ms"], f'[{e["label"]}]') for e in rows)
            write_text(folder / "events.json", dump({"audio_events": rows, "stats": event_stats(rows)}))
    for fmt in args.format:
        if fmt in ("srt", "vtt"):
            write_text(folder / ("subtitle." + fmt), captions(cues, fmt))
        elif fmt == "json":
            write_text(folder / "result.json", dump(result))
        else:
            write_text(folder / ("transcript." + fmt), "\n".join(notes if fmt == "md" else lines) + "\n")
    return list(dict.fromkeys(warnings))


def run_media(command, *args, cwd=None):
    if not shutil.which(command):
        raise ValueError(f"{command} is required for this operation")
    proc = subprocess.run([command, "-v", "error", *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode:
        raise ValueError(f"{command}: {proc.stderr.decode(errors='replace')[:400]}")
    return proc.stdout


def probe(path, track):
    if not path.is_file() or path.suffix.lower() not in AUDIO | VIDEO:
        raise ValueError(f"Unsupported or missing input: {path.name}")
    if track is None and path.suffix.lower() in SINGLE_TRACK and not shutil.which("ffprobe"):
        if path.suffix.lower() == ".wav":
            try:
                with wave.open(str(path)) as stream:
                    return {"duration_ms": round(1000 * stream.getnframes() / stream.getframerate())}
            except (wave.Error, EOFError):
                pass
        return {"duration_ms": None}
    data = json.loads(run_media("ffprobe", "-show_entries",
                                "format=start_time,duration:stream=index,codec_type,start_time:stream_tags=language,title",
                                "-of", "json", path))
    info = data["format"]
    media = {"duration_ms": round(float(info["duration"]) * 1000) if "duration" in info else None}
    streams = [s for s in data["streams"] if s["codec_type"] == "audio"]
    if path.suffix.lower() in VIDEO or track is not None or len(streams) != 1:
        base = float(info.get("start_time", 0))
        media["tracks"] = [{"track": i, **stream.get("tags", {}),
                            "offset_ms": round(1000 * (float(stream.get("start_time", base)) - base))}
                           for i, stream in enumerate(streams)]
    return media


def extract(path, media, track, temp):
    if "tracks" not in media:
        return path, 0
    tracks = media["tracks"]
    if not tracks:
        raise ValueError("No audio track")
    if track is None and len(tracks) > 1:
        raise ValueError(f"Choose --track from {tracks}")
    index = track or 0
    if not 0 <= index < len(tracks):
        raise ValueError("Invalid --track")
    dest = temp / (path.stem + ".flac")
    run_media("ffmpeg", "-n", "-i", path, "-map", f"0:a:{index}", "-ac", "1", "-ar", "16000", dest)
    return dest, tracks[index]["offset_ms"]


def render_video(path, folder, mode):
    dest = folder / (mode + ".mkv")
    if dest.exists():
        raise FileExistsError(dest)
    if not (folder / "subtitle.srt").read_text(encoding="utf-8").strip():
        raise ValueError("No timed text to embed")
    if mode == "soft":
        options = ["-i", "subtitle.srt", "-map", "0:v:0", "-map", "0:a?", "-map", "1:s:0", "-c", "copy"]
    else:
        options = ["-map", "0:v:0", "-map", "0:a?", "-vf", "subtitles=subtitle.srt", "-c:v", "libx264", "-c:a", "copy"]
    with TemporaryDirectory(dir=folder) as tmp:
        target = Path(tmp) / dest.name
        run_media("ffmpeg", "-n", "-i", path, *options, target, cwd=folder)
        target.rename(dest)


def events(api, args):
    if api.caps.get("audio_tagging") is not True:
        raise ValueError("Audio tagging unavailable")
    folder = args.output.resolve()
    path = args.file.resolve()
    media = probe(path, args.track)
    with TemporaryDirectory() as temp:
        audio, offset = extract(path, media, args.track, Path(temp))
        api.check_upload([audio])
        fields = {"with_scene": True}
        if args.scene_preset:
            fields["scene_preset"] = args.scene_preset
        data = api.call("audio/tag", "POST", files=[("file", audio)], fields=fields)
        rows = event_rows(data, args.labels, offset, media["duration_ms"])
        result = {"audio_events": rows, "stats": event_stats(rows)}
        if data.get("scene_timeline") is not None:
            result["scene_timeline"] = event_rows({"audio_events": data["scene_timeline"]}, [], offset, media["duration_ms"])
        folder.mkdir(parents=True, exist_ok=True)
        if "json" in args.format:
            write_text(folder / "events.json", dump(result))
        if "csv" in args.format:
            with (folder / "events.csv").open("x", encoding="utf-8", newline="") as stream:
                table = csv.DictWriter(stream, ["label", "start_ms", "end_ms", "confidence"], extrasaction="ignore")
                table.writeheader()
                table.writerows(rows)
        if "srt" in args.format:
            write_text(folder / "events.srt", captions([(r["start_ms"], r["end_ms"], f'[{r["label"]}]') for r in rows], "srt"))
        if args.clips:
            for i, row in enumerate(rows, 1):
                run_media("ffmpeg", "-n", "-i", audio, "-ss", str((row["start_ms"] - offset) / 1000),
                          "-t", str((row["end_ms"] - row["start_ms"]) / 1000), folder / f"event-{i:04}.wav")
    return {"folder": str(folder), "stats": result["stats"]}


def tasks(api, args):
    if args.action == "list":
        rows = []
        for row in api.tasks(args.status, args.filename):
            if args.since or args.until:
                day = date.fromisoformat(row["created_at"][:10])
                if (args.since and day < args.since) or (args.until and day > args.until):
                    continue
            rows.append(row)
            if len(rows) == args.limit:
                break
        return rows
    if args.action == "get":
        return api.call("tasks/" + args.id)
    if args.action == "export":
        results = {}
        for task_id in dict.fromkeys(args.ids):
            task = api.call("tasks/" + task_id)
            if task["status"] != "completed":
                raise ValueError(f'{task_id}: {task["status"]}')
            folder = args.output / task_id
            warnings = export_result(task["result"], folder, args)
            results[task_id] = {"folder": str(folder), "warnings": warnings}
        return results
    if api.history.get("intent") is not True:
        raise ValueError("Service lacks safe cancel/delete intents")
    if args.action == "delete" and not any(
            row["task_id"] == args.id and row.get("can_delete") is True for row in api.tasks()):
        raise ValueError(f"Not deletable: {args.id}")
    result = api.call("tasks/" + args.id, "DELETE", query={"intent": args.action})
    if args.action == "cancel":
        result["status"] = api.wait(args.id, args.wait)["status"]
    return {args.id: result}


def scan(args):
    paths = {}
    output = args.output.resolve()
    for path in args.paths:
        if path.is_dir():
            candidates = path.rglob("*") if args.recursive else path.iterdir()
            for p in sorted(candidates):
                if (p.suffix.lower() in AUDIO | VIDEO and p.is_file() and not p.is_symlink()
                        and output not in p.resolve().parents):
                    paths[p.resolve()] = None
        else:
            paths[path.resolve()] = None
    if not paths:
        raise ValueError("No supported files")
    for path in paths:
        try:
            paths[path] = {**probe(path, args.track), "bytes": path.stat().st_size}
        except (ValueError, OSError) as exc:
            paths[path] = {"error": str(exc)}
    durations = [item.get("duration_ms") for item in paths.values()]
    summary = {"count": len(paths), "bytes": sum(item.get("bytes", 0) for item in paths.values()),
               "known_duration_ms": sum(d or 0 for d in durations), "unknown_duration": durations.count(None)}
    return paths, summary


def save(path, text):
    # The journal and its report are the only mutable files in a batch.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temp:
        temp.write(text)
    Path(temp.name).replace(path)


def process(api, args, path, info, record, checkpoint, folder):
    status = record["status"]
    task = None
    if status == "unconfirmed":
        if not args.recover:
            raise ValueError("Check tasks list, then use --recover TASK_ID with this file")
        task = api.call("tasks/" + args.recover)
        name = upload_name(path.with_suffix(".flac") if "tracks" in info else path)
        if task["status"] == "not_found" or task["task_id"] != args.recover or task.get("wav_name") != name:
            raise ValueError("Task not found or upload name does not match")
        record.update(task_id=args.recover, status=task["status"])
        checkpoint()
    if status in ("failed", "cancelled", "not_found") and not args.retry_failed:
        raise ValueError("Review task before --retry-failed")
    if status == "completed" and record.get("export") == args.export:
        if all((folder / name).is_file() for name in record.get("files", [])):
            return
    if status in ("new", "failed", "cancelled", "not_found"):
        with TemporaryDirectory() as temp:
            audio, offset = extract(path, info, args.track, Path(temp))
            api.check_upload([audio])
            record.update(status="unconfirmed", offset_ms=offset, task_id=None)
            checkpoint()
            try:
                reply = api.call("asr", "POST", fields=record["params"], files=[("file", audio)])
            except ValueError as exc:
                if isinstance(exc.__cause__, error.HTTPError) and exc.__cause__.code in (400, 401, 413, 422, 429, 503):
                    record["status"] = "failed"
                raise
            record.update(status="pending", task_id=identifier(reply["task_id"]))
            checkpoint()
    if task is None or task["status"] in ACTIVE:
        task = api.wait(record["task_id"], args.wait)
    record["status"] = task["status"]
    if task["status"] != "completed":
        raise ValueError(f'Task {task["status"]}')
    warnings = export_result(task["result"], folder, args, record["offset_ms"], info["duration_ms"])
    if args.video and path.suffix.lower() in VIDEO:
        # Only the first export option (sidecar formats) can change without affecting the video.
        same_video = record.get("export", [])[1:] == args.export[1:]
        if not same_video or not (folder / f"{args.video}.mkv").is_file():
            render_video(path, folder, args.video)
    record.update(export=args.export, warnings=warnings, files=[p.name for p in folder.iterdir() if p.is_file()])


def batch(api, args, paths, summary):
    params = {k: v for k, v in {"language": args.language, "with_words": args.words, "diarize": args.diarize,
              "scene_preset": args.scene_preset, "max_segment": args.max_segment}.items() if v is not None}
    if args.identify:
        if api.caps.get("speaker_identification") is not True:
            raise ValueError("Speaker identification unavailable")
        if api.policy.get("speaker_auto_enroll") is not False and not args.allow_enroll:
            raise ValueError("Automatic voiceprint enrollment enabled or unknown. Use speakers identify for a single voice.")
        params.update(diarize=True, identify_speakers=True, return_speaker_id=True)
    if (args.events or args.labels) and api.caps.get("audio_tagging") is not True:
        raise ValueError("Audio tagging unavailable")
    args.export = [args.format, args.events, args.labels, args.video]
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    journal, report = root / "manifest.json", root / "report.md"
    if journal.exists():
        if not (args.resume or args.retry_failed or args.recover):
            raise ValueError("Existing batch: pass --resume or use another output folder")
        state = json.loads(journal.read_text(encoding="utf-8"))
        if state.get("service") != api.url or state.get("version") != 1:
            raise ValueError("Batch belongs to another service or version")
        # Earlier v1 manifests stored the event filter as a comma-separated string.
        for item in state["files"].values():
            export = item.get("export")
            if export and isinstance(export[2], str):
                export[2] = [label.strip() for label in export[2].split(",") if label.strip()]
    else:
        if args.recover:
            raise ValueError("No batch to recover in this output folder")
        if report.exists():
            raise FileExistsError(report)
        state = {"version": 1, "service": api.url, "files": {}}

    def checkpoint():
        save(journal, dump(state))

    done = 0
    rows = []
    for path, info in paths.items():
        pause = False
        row = {"name": path.name, "status": "new", "params": params}
        try:
            if "error" in info:
                raise ValueError(info["error"])
            key = hashlib.sha256(dump([str(path), params, args.track]).encode())
            with path.open("rb") as source:
                while chunk := source.read(1024 * 1024):
                    key.update(chunk)
            digest = key.hexdigest()
            if args.recover and state["files"].get(digest, {}).get("status") != "unconfirmed":
                raise ValueError("No unconfirmed submission for this file and request")
            row = state["files"].setdefault(digest, row)
            row["folder"] = f"{path.stem[:48]}-{digest[:12]}"
            row.pop("error", None)
            process(api, args, path, info, row, checkpoint, root / row["folder"])
            done += 1
        except (OSError, ValueError, KeyError) as exc:
            row["error"] = str(exc)
            pause = isinstance(exc.__cause__, error.HTTPError) and exc.__cause__.code in (401, 429, 503)
        checkpoint()
        rows.append(row)
        if pause or row["status"] in (*ACTIVE, "unconfirmed"):
            break
    lines = [f'# ASR · {done}/{len(paths)}', "", f"Not started: {len(paths) - len(rows)}", ""]
    for row in rows:
        name = html.escape(" ".join(row["name"].splitlines()))
        lines.append(f'- {name} · {row["status"]} · {row.get("task_id") or "-"} · {row.get("folder", "-")}')
        if row.get("error"):
            lines.append("  - " + html.escape(" ".join(row["error"].splitlines())))
        if row.get("warnings"):
            lines.append("  - " + html.escape(", ".join(row["warnings"])))
    save(report, "\n".join(lines) + "\n")
    print(dump({**summary, "completed": done, "report": str(report), "items": rows}), end="")
    return 0 if done == len(paths) else 1


def formats(allowed):
    def parse_formats(value):
        items = list(dict.fromkeys(value.split(",")))
        if not set(items) <= set(allowed.split(",")):
            raise argparse.ArgumentTypeError("Choose comma-separated formats from " + allowed)
        return items
    return parse_formats


def arguments():
    cli = argparse.ArgumentParser(description=__doc__, epilog="Service root: ASR_URL. Credentials: ASR_API_KEY.")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Check service, capabilities and deployment policy")
    run = commands.add_parser("transcribe", help="Queue files or directories, save results and a resume journal")
    run.add_argument("paths", type=Path, nargs="+")
    run.add_argument("--recursive", action="store_true")
    run.add_argument("--preview", action="store_true", help="Inspect inputs locally without contacting the service")
    run.add_argument("--resume", action="store_true", help="Reuse matching task IDs and completed exports")
    run.add_argument("--retry-failed", action="store_true", help="Resume and resubmit failed, cancelled or expired jobs")
    run.add_argument("--recover", metavar="TASK_ID", type=identifier,
                     help="Link one unconfirmed file to its verified task without uploading it")
    run.add_argument("--language")
    run.add_argument("--diarize", action=argparse.BooleanOptionalAction)
    run.add_argument("--identify", action="store_true", help="Match enrolled speakers")
    run.add_argument("--allow-enroll", action="store_true", help="Consent to server-side automatic enrollment")
    run.add_argument("--max-segment", type=int, choices=range(1, 31), metavar="1..30")
    run.add_argument("--video", choices=["soft", "burn"], help="Also create an MKV with soft or burned subtitles")
    tag = commands.add_parser("events", help="Detect sounds and scenes without transcription")
    tag.add_argument("file", type=Path)
    tag.add_argument("--clips", action="store_true", help="Extract matched sounds as WAV")
    tag.add_argument("--format", type=formats("csv,srt,json"), default="json")
    for cmd in (run, tag):
        cmd.add_argument("--track", type=int, help="Audio track number (zero-based)")
        cmd.add_argument("--scene-preset", choices=PRESETS)

    people = commands.add_parser("speakers", help="Manage authorized voiceprints").add_subparsers(dest="action", required=True)
    for action in ("list", "get", "identify", "enroll", "update", "add", "remove", "delete"):
        op = people.add_parser(action)
        if action in ("get", "update", "add", "remove", "delete"):
            op.add_argument("id", type=identifier)
        if action == "remove":
            op.add_argument("template", type=int)
        if action in ("enroll", "update"):
            op.add_argument("--name", required=action == "enroll")
            op.add_argument("--note", default="" if action == "enroll" else None)
        if action in ("enroll", "add", "identify"):
            op.add_argument("files", type=Path, nargs="+" if action == "enroll" else 1)
        if action in ("enroll", "add"):
            op.add_argument("--consent", required=True, action="store_true", help="Subject consent obtained")
        if action in ("delete", "remove"):
            op.add_argument("--confirm", required=True, action="store_true")

    history = commands.add_parser("tasks", help="Search, inspect, export, cancel or delete tasks")
    ops = history.add_subparsers(dest="action", required=True)
    query = ops.add_parser("list")
    query.add_argument("--filename")
    query.add_argument("--status", choices=[*ACTIVE, "completed", "failed", "cancelled"])
    query.add_argument("--limit", type=int, default=50, help="Maximum returned rows, 0 for all pages")
    query.add_argument("--since", type=date.fromisoformat, help="Inclusive creation date YYYY-MM-DD")
    query.add_argument("--until", type=date.fromisoformat, help="Inclusive creation date YYYY-MM-DD")
    ops.add_parser("get").add_argument("id", type=identifier)
    exp = ops.add_parser("export")
    cancel = ops.add_parser("cancel")
    delete = ops.add_parser("delete")
    exp.add_argument("ids", nargs="+", type=identifier)
    for cmd in (cancel, delete):
        cmd.add_argument("id", type=identifier)
        cmd.add_argument("--confirm", required=True, action="store_true")
    for cmd in (run, cancel):
        cmd.add_argument("--wait", type=int, default=3600 if cmd == run else 30, help="Polling budget in seconds per task")
    for cmd in (run, exp):
        cmd.add_argument("--format", type=formats("txt,srt,vtt,md,json"), default="txt,srt")
        cmd.add_argument("--words", action=argparse.BooleanOptionalAction,
                         help="Use valid word boundaries for subtitle timing")
        cmd.add_argument("--events", action="store_true", help="Include sound events in timed subtitles")
    for cmd in (run, exp, tag):
        cmd.add_argument("--label", dest="labels", action="append", default=[],
                         help="One complete sound event name. Repeat for more labels. Implies --events for ASR")
        cmd.add_argument("-o", "--output", type=Path, default=Path("asr-output"))
    args = cli.parse_args()
    if args.command == "transcribe":
        if args.recover and (len(args.paths) != 1 or args.paths[0].is_dir() or args.preview or args.retry_failed):
            cli.error("--recover requires one file and cannot be used with --preview or --retry-failed")
        if args.identify and args.diarize is False:
            cli.error("--identify requires diarization")
        if args.video and "srt" not in args.format:
            args.format.append("srt")
    if getattr(args, "limit", 0) < 0 or getattr(args, "wait", 0) < 0:
        cli.error("--limit and --wait cannot be negative")
    return args


def main():
    args = arguments()
    if args.command == "transcribe":
        paths, summary = scan(args)
        if args.preview:
            print(dump({**summary, "inputs": {str(p): info for p, info in paths.items()}}), end="")
            return int(any("error" in info for info in paths.values()))
        print(dump(summary), file=sys.stderr, flush=True)
        return batch(Service(), args, paths, summary)
    api = Service()
    if args.command == "status":
        result = {"health": api.call("health"), "capabilities": api.caps, "policy": api.policy}
    else:
        result = {"tasks": tasks, "speakers": speakers, "events": events}[args.command](api, args)
    print(dump(result), end="")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
