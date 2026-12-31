"""Exercise the actual CLI over loopback. No ASR weights, credentials or external services."""
import csv
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit
import wave

CLIENT = Path(__file__).resolve().parents[1] / "scripts/asr.py"
FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        m = self.server
        url = urlsplit(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        path = url.path.removeprefix("/v2/")
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        m.calls.append((self.command, path, query, body, self.headers.get("Authorization")))
        status = 200
        if path == "capabilities":
            data = m.caps
        elif path == "health":
            data = {"status": "ready"}
        elif path == "policy":
            data = m.policy
        elif path == "asr":
            m.posts += 1
            if m.disconnect:
                self.close_connection = True
                return
            status = m.submit_status
            data = {"task_id": f"id-{m.posts}"}
        elif path == "audio/tag":
            data = {"audio_events": m.result["audio_events"], "scene_timeline": [
                {"start_ms": 0, "end_ms": 1000, "label": "speech"}]}
        elif path == "tasks":
            if "cursor" in query:
                data = {"tasks": [{"task_id": "old", "created_at": "2026-03-10", "wav_name": "a%.wav", "can_delete": True}]}
            else:
                data = {"tasks": [{"task_id": "new", "created_at": "2026-03-12", "wav_name": "a%.wav",
                                   "can_delete": False}], "next_cursor": "old|1+%"}
        elif path.startswith("tasks/") and self.command == "DELETE":
            data = {"status": "cancelled" if query["intent"] == "cancel" else "deleted"}
        elif path.startswith("tasks/"):
            status = m.read_status
            task_id = path[6:]
            data = {"task_id": task_id, "wav_name": m.names.get(task_id),
                    "status": m.states.get(task_id, "completed"), "result": m.result}
        else:
            data = {"matched": False}
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    do_PATCH = do_POST = do_DELETE = do_GET


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = HTTPServer(("127.0.0.1", 0), Endpoint)
        cls.base = f"http://127.0.0.1:{cls.api.server_port}"
        cls.thread = threading.Thread(target=cls.api.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.api.shutdown()
        cls.thread.join()
        cls.api.server_close()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "asr-output"
        self.sample = self.root / '发言 $ & ".wav'
        with wave.open(str(self.sample), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(bytes(32000))
        self.api.posts, self.api.calls = 0, []
        self.api.disconnect = False
        self.api.policy = {"speaker_auto_enroll": False, "max_upload_bytes": 100000}
        self.api.caps = {"task_history": {"intent": True, "policy": True, "paged": True},
                         "speaker_identification": True, "audio_tagging": True}
        self.api.states, self.api.read_status = {}, 200
        self.api.names = {}
        self.api.submit_status = 200
        self.api.result = {
            "segments": [{"text": "C++ & tea.", "speaker": "A", "start": 0, "end": 0.8,
                          "words": [{"text": "C++", "start": 0.12, "end": 0.3},
                                    {"text": "tea", "start": 0.5, "end": 0.75}]},
                         {"text": "ok", "start": 0.8, "end": 1.0}],
            "audio_events": [{"label": label, "start_ms": start, "end_ms": end, "confidence": 0.8}
                             for label, start, end in (("Laugh", 0, 200), ("Music", 50, 150), ("Laugh", 100, 300))],
        }

    def cli(self, *args, code=0, env=None):
        result = subprocess.run([sys.executable, "-ISB", CLIENT, *args], cwd=self.root, capture_output=True,
                                text=True, timeout=20, env={**os.environ, "ASR_URL": self.base, "NO_PROXY": "*",
                                "ASR_API_KEY": "test-only", **(env or {})})
        self.assertNotIn("test-only", result.stdout + result.stderr)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout) if result.stdout else result.stderr

    def test_local_preview_and_no_media_dependencies(self):
        env = {"PATH": ""}
        preview = self.cli("transcribe", self.sample, "--preview", env=env)
        self.assertEqual(preview["known_duration_ms"], 1000)
        self.assertEqual(self.api.calls, [])
        self.assertFalse(self.out.exists())
        self.cli("transcribe", self.sample, env=env)
        self.assertEqual(self.api.posts, 1)

    def test_track_requires_probe_before_upload(self):
        for command in ("transcribe", "events"):
            self.cli(command, self.sample, "--track", "0", env={"PATH": ""}, code=1)
        self.assertFalse(any(r[0] == "POST" for r in self.api.calls))

    @unittest.skipUnless(FFMPEG, "selecting audio tracks requires FFmpeg and FFprobe")
    def test_multitrack_audio_uploads_only_the_selected_tone(self):
        audio = self.root / "two.m4a"
        subprocess.run(["ffmpeg", "-v", "error", "-i", self.sample, "-f", "lavfi", "-i", "sine=d=1",
                        "-map", "0:a", "-map", "1:a", "-c:a", "aac", audio], check=True)
        self.cli("events", audio, env={"PATH": ""}, code=1)
        preview = self.cli("transcribe", audio, "--preview")
        info = preview["inputs"][str(audio.resolve())]
        self.assertEqual([s["track"] for s in info.get("tracks", [])], [0, 1])
        self.cli("transcribe", audio, code=1)
        self.cli("events", audio, "--track", "2", code=1)
        self.assertFalse(any(r[0] == "POST" for r in self.api.calls))
        self.cli("transcribe", audio, "--track", "1", "--resume")
        self.cli("events", audio, "--track", "1", "-o", "sounds")
        uploads = [r[3] for r in self.api.calls if r[0] == "POST"]
        self.assertEqual(len(uploads), 2)
        for body in uploads:
            self.assertNotIn(audio.read_bytes(), body)
            payload = body.split(b"application/octet-stream\r\n\r\n")[1].rsplit(b"\r\n--", 1)[0]
            self.assertTrue(payload.startswith(b"fLaC"))
            pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", "-", "-f", "s16le", "-"], input=payload)
            self.assertTrue(any(pcm), "the first track is silent")

    def test_batch_deduplicates_paths_not_names_and_records_independent_failures(self):
        sub = self.root / "sub"
        sub.mkdir()
        shutil.copy(self.sample, sub)
        self.api.states["id-1"] = "failed"
        args = ("transcribe", ".", self.sample, "--recursive", "--words", "--diarize", "--language", "zh",
                "--format", "txt,srt,vtt,json,md")
        result = self.cli(*args, code=1)
        self.assertEqual(result["completed"], 1)
        self.assertEqual(len({r["folder"] for r in result["items"]}), 2)
        self.assertTrue((self.out / "report.md").exists())
        journal = (self.out / "manifest.json").read_text()
        self.assertNotIn("test-only", journal)
        self.assertNotIn(str(self.root), journal)
        self.cli(*args, "--resume", code=1)
        self.assertEqual(self.api.posts, 2)
        self.cli(*args, "--retry-failed")
        self.assertEqual(self.api.posts, 3)
        self.cli(*args, "--resume")
        self.assertEqual(self.api.posts, 3)
        post = next(r for r in self.api.calls if r[1] == "asr")
        self.assertIn(b'name="with_words"\r\n\r\ntrue', post[3])
        self.assertNotIn(str(self.root).encode(), post[3])
        self.assertEqual(post[-1], "Bearer test-only")
        self.assertEqual(len(list(self.out.glob("*/subtitle.vtt"))), 2)

    def test_resume_status_outage_and_changed_options(self):
        self.api.read_status = 503
        result = self.cli("transcribe", self.sample, code=1)
        self.assertEqual(result["items"][0]["task_id"], "id-1")
        self.api.read_status = 200
        self.cli("transcribe", self.sample, "--resume")
        self.cli("transcribe", self.sample, "--resume", "--format", "md")
        self.assertEqual(self.api.posts, 1)
        self.cli("transcribe", self.sample, "--resume", "--language", "zh")
        self.assertEqual(self.api.posts, 2)

    def test_backpressure_stops_uploads_until_explicit_retry(self):
        shutil.copy(self.sample, self.root / "b.wav")
        for status in (429, 503):
            self.api.submit_status = status
            result = self.cli("transcribe", ".", "-o", f"batch{status}", code=1)
            self.assertEqual(len(result["items"]), 1)
            self.assertEqual(result["completed"], 0)
            self.api.submit_status = 200
            self.cli("transcribe", ".", "-o", f"batch{status}", "--retry-failed")
        self.assertEqual(self.api.posts, 6)

    def test_resume_cannot_change_server_or_overwrite_existing_exports(self):
        result = self.cli("transcribe", self.sample)
        path = self.out / result["items"][0]["folder"] / "transcript.txt"
        path.write_text("human correction")
        self.cli("transcribe", self.sample, "--resume")
        self.assertEqual(path.read_text(), "human correction")
        journal = self.out / "manifest.json"
        journal.write_text(journal.read_text().replace(self.base, "https://other.invalid"))
        self.cli("transcribe", self.sample, "--resume", code=1)
        self.assertEqual(self.api.posts, 1)

    def test_rejects_excess_uploads_locally(self):
        self.api.policy["max_upload_bytes"] = 100
        self.cli("transcribe", self.sample, code=1)
        self.cli("events", self.sample, code=1)
        self.cli("speakers", "identify", self.sample, code=1)
        self.assertFalse(any(r[0] == "POST" for r in self.api.calls))

    def test_pending_stops_further_uploads_and_timeout_resumes(self):
        shutil.copy(self.sample, self.root / "b.wav")
        self.api.states["id-1"] = "processing"
        self.cli("transcribe", ".", "--wait", "0", code=1)
        self.assertEqual(self.api.posts, 1)
        self.api.states.clear()
        self.cli("transcribe", ".", "--resume")
        self.assertEqual(self.api.posts, 2)

    def test_unconfirmed_post_is_not_repeated(self):
        self.api.disconnect = True
        self.cli("transcribe", self.sample, code=1)
        self.api.disconnect = False
        self.cli("transcribe", self.sample, "--retry-failed", code=1)
        self.assertEqual(self.api.posts, 1)

    def test_recover_verified_task_and_resume_remaining_files(self):
        first = self.root / "a.wav"
        shutil.copy(self.sample, first)
        self.api.disconnect = True
        self.cli("transcribe", ".", code=1)
        self.api.disconnect = False
        self.api.names = {"other": "b.wav", "id-1": "a.wav"}
        self.api.states["missing"] = "not_found"
        for task_id in ("other", "missing"):
            self.cli("transcribe", first, "--recover", task_id, code=1)
        self.cli("transcribe", self.sample, "--recover", "id-1", code=1)
        self.cli("transcribe", ".", "--recover", "id-1", code=2)
        self.assertEqual(self.api.posts, 1)
        records = json.loads((self.out / "manifest.json").read_text())["files"].values()
        self.assertEqual([(r["name"], r["status"], r.get("task_id")) for r in records],
                         [("a.wav", "unconfirmed", None)])
        self.api.states["id-1"] = "processing"
        result = self.cli("transcribe", first, "--recover", "id-1", "--wait", "0", code=1)
        self.assertEqual(result["items"][0]["task_id"], "id-1")
        self.api.states.clear()
        result = self.cli("transcribe", ".", "--resume")
        self.assertEqual([r["task_id"] for r in result["items"]], ["id-1", "id-2"])
        self.assertEqual(self.api.posts, 2)
        self.cli("transcribe", first, "--recover", "other", code=1)

    def test_speaker_operations_and_consent(self):
        self.cli("speakers", "add", "u", self.sample, code=2)
        self.cli("speakers", "enroll", "--name", "Guest", self.sample, code=2)
        self.cli("speakers", "delete", "u", code=2)
        self.assertFalse(self.api.calls)
        self.cli("speakers", "enroll", "--name", "Guest", self.sample, self.sample, "--consent")
        self.assertEqual(self.api.calls[-1][3].count(b'name="files"'), 2)
        self.assertIn(b'name="consent"\r\n\r\ntrue', self.api.calls[-1][3])
        self.cli("speakers", "add", "u", self.sample, "--consent")
        self.assertEqual(self.api.calls[-1][:2], ("POST", "speakers/u/templates"))
        self.cli("speakers", "update", "u", "--note", "verified")
        self.assertEqual(json.loads(self.api.calls[-1][3]), {"note": "verified"})
        self.cli("speakers", "remove", "u", "3", "--confirm")
        self.assertEqual(self.api.calls[-1][:2], ("DELETE", "speakers/u/templates/3"))
        self.cli("speakers", "identify", self.sample)
        self.assertEqual(self.api.calls[-1][:2], ("POST", "speakers/identify"))

    def test_no_implicit_enrollment(self):
        self.api.policy["speaker_auto_enroll"] = True
        self.cli("transcribe", self.sample, "--identify", code=1)
        self.api.caps["task_history"]["policy"] = False
        self.cli("transcribe", self.sample, "--identify", code=1)
        self.assertEqual(self.api.posts, 0)
        self.cli("transcribe", self.sample, "--identify", "--allow-enroll")
        body = next(r[3] for r in self.api.calls if r[1] == "asr")
        self.assertIn(b'name="identify_speakers"\r\n\r\ntrue', body)

    def test_search_and_explicit_intents(self):
        rows = self.cli("tasks", "list", "--filename", "A%", "--until", "2026-03-11", "--limit", "1")
        self.assertEqual([r["task_id"] for r in rows], ["old"])
        self.assertEqual(self.api.calls[-1][2]["cursor"], "old|1+%")
        self.cli("tasks", "delete", "new", "--confirm", code=1)
        self.assertFalse(any(r[0] == "DELETE" for r in self.api.calls))
        self.cli("tasks", "delete", "old", "--confirm")
        self.assertEqual(self.api.calls[-1][2], {"intent": "delete"})
        self.api.states["new"] = "cancelled"
        self.cli("tasks", "cancel", "new", "--confirm")
        self.assertEqual(self.api.calls[-2][2], {"intent": "cancel"})
        self.assertEqual(self.api.calls[-1][:2], ("GET", "tasks/new"))

    def test_only_export_accepts_multiple_task_ids(self):
        for action in ("cancel", "delete"):
            self.cli("tasks", action, "old", "new", "--confirm", code=2)
        self.assertFalse(self.api.calls)
        self.assertEqual(set(self.cli("tasks", "export", "old", "new")), {"old", "new"})

    def test_legacy_is_read_only(self):
        self.api.caps = {}
        self.cli("tasks", "cancel", "old", "--confirm", code=1)
        self.cli("tasks", "delete", "old", "--confirm", code=1)
        self.assertFalse(any(r[0] == "DELETE" for r in self.api.calls))
        self.assertEqual(self.cli("tasks", "list", "--filename", "absent"), [])
        self.assertNotIn("paged", self.api.calls[-1][2])

    def test_given_id_cannot_escape_tasks_or_output(self):
        self.cli("tasks", "export", "../new", code=2)
        self.cli("tasks", "cancel", "old?intent=delete", "--confirm", code=2)
        self.assertFalse(self.api.calls)

    def test_task_export_preserves_words_punctuation_and_safe_fallback(self):
        segs = self.api.result["segments"]
        segs[1]["words"] = [{"start": 1.2, "end": 0.9}]
        segs.append({"text": "end", "start": 1.1, "end": 1.1})
        self.cli("tasks", "export", "old", "--words", "--format", "srt,vtt,txt", "--label", "Music")
        target = self.out / "old"
        srt = (target / "subtitle.srt").read_text()
        self.assertIn("00:00:00,120 --> 00:00:00,750\nA: C++ & tea.", srt)
        self.assertIn("00:00:00,800 --> 00:00:01,000", srt)
        self.assertIn("[Music]", srt)
        self.assertNotIn("Laugh", srt)
        self.assertNotIn("00:00:01,100", srt)
        self.assertIn("end", (target / "transcript.txt").read_text())
        vtt = (target / "subtitle.vtt").read_text()
        self.assertTrue(vtt.startswith("WEBVTT\n\n"))
        self.assertIn("C++ &amp; tea.", vtt)

    def test_missing_word_boundaries_do_not_shorten_a_partially_aligned_sentence(self):
        self.api.result["segments"][0]["words"].pop()
        self.cli("tasks", "export", "old", "--words")
        self.assertIn("00:00:00,000 --> 00:00:00,800", (self.out / "old/subtitle.srt").read_text())

    def test_events_overlap_scene_and_silence(self):
        result = self.cli("events", self.sample, "--format", "json,csv,srt", "--label", "laugh")
        self.assertEqual(result["stats"]["Laugh"], {"count": 2, "duration_ms": 300})
        with (self.out / "events.csv").open() as f:
            self.assertEqual(len(list(csv.DictReader(f))), 2)
        self.assertIn("scene_timeline", json.loads((self.out / "events.json").read_text()))
        self.assertEqual(self.api.posts, 0)
        self.api.result["audio_events"] = []
        self.cli("events", self.sample, "-o", "silence")
        self.assertEqual(json.loads((self.root / "silence/events.json").read_text())["audio_events"], [])
        self.api.caps["audio_tagging"] = False
        self.cli("events", self.sample, code=1)
        self.assertEqual(self.api.calls[-1][1], "capabilities")

    def test_repeated_labels_preserve_commas_in_all_exports(self):
        self.api.result["audio_events"][0]["label"] = "Narration, monologue"
        labels = ("--label", "narration, monologue", "--label", "Music")
        self.cli("events", self.sample, *labels, "-o", "sounds")
        self.cli("transcribe", self.sample, *labels)
        self.cli("tasks", "export", "id-1", *labels, "-o", "history")
        files = list(self.root.rglob("events.json"))
        self.assertEqual(len(files), 3)
        for path in files:
            events = json.loads(path.read_text())["audio_events"]
            self.assertEqual([e["label"] for e in events], ["Narration, monologue", "Music"])

    @unittest.skipUnless(FFMPEG, "video requires FFmpeg and FFprobe")
    def test_video_track_offset_mux_and_clips(self):
        video = self.root / "双语 's.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x120:duration=2",
                        "-i", self.sample, "-itsoffset", "0.5", "-i", self.sample,
                        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "mpeg4", "-c:a", "pcm_s16le",
                        video], check=True)
        original = video.read_bytes()
        self.cli("transcribe", video, code=1)
        self.assertEqual(self.api.posts, 0)
        result = self.cli("transcribe", video, "--track", "1", "--video", "soft", "--label", "Music", "--no-words", "--resume")
        folder = self.out / result["items"][0]["folder"]
        srt = (folder / "subtitle.srt").read_text()
        self.assertIn("00:00:00,500 --> 00:00:01,300", srt)
        self.assertIn("00:00:00,550 --> 00:00:00,650", srt)
        timed = self.cli("transcribe", video, "--track", "1", "--words", "--resume")
        refined = self.out / timed["items"][0]["folder"] / "subtitle.srt"
        self.assertIn("00:00:00,620 --> 00:00:01,250", refined.read_text())
        self.assertIn(b".flac", next(r[3] for r in self.api.calls if r[1] == "asr"))
        codecs = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                                          "-of", "csv=p=0", folder / "soft.mkv"], text=True)
        self.assertIn("subtitle", codecs)
        self.assertEqual(codecs.count("audio"), 2)
        self.cli("events", video, "--track", "1", "--label", "Music", "--clips", "-o", "clips")
        with wave.open(str(self.root / "clips/event-0001.wav")) as f:
            self.assertAlmostEqual(f.getnframes() / f.getframerate(), 0.1, places=2)
        self.assertEqual(video.read_bytes(), original)

    @unittest.skipUnless(FFMPEG, "video requires FFmpeg and FFprobe")
    def test_resume_adds_sidecars_without_recreating_video(self):
        video = self.root / "movie.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x120:duration=1",
                        "-i", self.sample, "-c:v", "mpeg4", video], check=True)
        args = ("transcribe", video, "--video", "soft", "--resume", "--format")
        result = self.cli(*args, "srt")
        folder = self.out / result["items"][0]["folder"]
        movie = folder / "soft.mkv"
        stamp = movie.stat().st_mtime_ns
        # Existing v1 batches stored the label filter as a string.
        journal = self.out / "manifest.json"
        batch = json.loads(journal.read_text())
        next(iter(batch["files"].values()))["export"] = [["srt"], False, "", "soft"]
        journal.write_text(json.dumps(batch))
        result = self.cli(*args, "srt,vtt")
        self.assertEqual(result["completed"], 1)
        self.assertTrue((folder / "subtitle.vtt").exists())
        self.assertEqual(movie.stat().st_mtime_ns, stamp)
        movie.unlink()
        self.cli(*args, "srt,vtt")
        self.assertTrue(movie.exists())
        self.assertEqual(self.api.posts, 1)

    @unittest.skipUnless(FFMPEG, "video requires FFmpeg and FFprobe")
    def test_burn_subtitles(self):
        if (" subtitles " not in subprocess.check_output(["ffmpeg", "-hide_banner", "-filters"], text=True)
                or "libx264 " not in subprocess.check_output(["ffmpeg", "-hide_banner", "-encoders"], text=True)):
            self.skipTest("FFmpeg build lacks libass or libx264")
        video = self.root / "movie.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=320x200:duration=1",
                        "-i", self.sample, "-c:v", "mpeg4", video], check=True)
        result = self.cli("transcribe", video, "--video", "burn")
        dest = self.out / result["items"][0]["folder"] / "burn.mkv"
        self.assertGreater(dest.stat().st_size, 0)
        self.assertNotIn("subtitle", subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                         "stream=codec_type", "-of", "csv=p=0", dest], text=True))


if __name__ == "__main__":
    unittest.main()
