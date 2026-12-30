import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

import run


class CorpusTest(unittest.TestCase):
    def test_changing_sentence_boundaries_does_not_change_words_or_speakers(self):
        words = [dict(text="a", start=0, end=1), dict(text="b", start=1, end=2)]
        a = dict(full_text="ab", speakers=["A"], segments=[
            dict(text="ab", speaker="A", start=0, end=2, words=words)])
        b = dict(a, segments=[dict(w, speaker="A", words=[w]) for w in words])
        self.assertEqual(run.changes(a, b), ["分段", "段时间"])
        b["segments"][1]["speaker"] = "B"
        self.assertIn("说话人", run.changes(a, b))

    def test_cluster_change_without_new_segment(self):
        previous = dict(full_text="a", segments=[dict(start=0, end=1, text="a", speaker="A")],
                        speakers=["A", "B"], warnings=["diarize"])
        current = dict(previous, speakers=["A", "B", "C"])
        self.assertEqual(run.changes(previous, current), ["说话人"])

    def test_profiles(self):
        quick = run.select("quick")
        full = run.select("benchmark")
        self.assertEqual((len(quick), len(full)), (56, 157))
        self.assertEqual(quick, full[:56])
        self.assertEqual(len({s["case"] for s in full}), 157)
        self.assertEqual(len({s["speaker"] for s in quick if s.get("config") == "aishell1_zh"}), 20)
        for samples, pairs in [(quick, 4), (full, 12)]:
            ids = [{s["id"] for s in samples if s.get("config") == key}
                   for key in ("urgent2024", "urgent2024_clean")]
            self.assertEqual(ids[0], ids[1])
            self.assertEqual(len(ids[0]), pairs)
        for profile, count in [("quick", 7), ("benchmark", 9)]:
            extra = run.select(profile, "specials")
            self.assertEqual(len(extra), count)
            self.assertEqual(len({s["id"] for s in extra}), count)
        self.assertEqual([full[n-1]["speaker"] for n in (66, 14, 16)], ["S0768", "S0768", "S0770"])

    def test_special_history_keeps_legacy_asr_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            samples = run.select("quick")
            health = dict(status="ready", capabilities=dict(
                offline_api=True, word_timestamps=False, speaker_labels=False))

            def reply(req):
                if req.method == "GET":
                    return httpx.Response(200, json=health)
                return httpx.Response(200, json=dict(segments=[dict(text="a", start=0, end=1)], full_text="a"))

            def invoke(matched=True, end=1000, engine="panns", failure=False, baseline=None, joined=False):
                extra = run.select("quick", "specials")
                paths = [Path(__file__)] * (len(samples) + len(extra))
                identity = dict(id="cam-same", kind="speaker", client_s=0.1, summary="同人", issues=[],
                                result=dict(matched=matched))
                event = dict(id="rain", kind="event", client_s=0.2, summary="雨声",
                             issues=["时间越界"] if failure else [],
                             result=dict(audio_events=[dict(label="Rain", start_ms=0, end_ms=end)]))
                suite = dict(context=dict(engine=engine), skipped=[], cases=[identity, event])
                if joined:
                    suite["cases"].append(dict(id="cam-joined", kind="diarization", issues=[], client_s=0.2,
                                               summary="双人", result=dict(full_text="a", segments=[])))
                client = httpx.Client(transport=httpx.MockTransport(reply), base_url="http://asr")
                args = ["--work-dir", tmp, "--local-specials"]
                if baseline:
                    args.extend(["--baseline", str(baseline)])
                with patch.object(run, "prepare", return_value=paths), patch.object(
                        run.httpx, "Client", return_value=client), patch.object(
                        run.specials, "evaluate", return_value=suite) as evaluate, patch.object(
                            run, "inspect_result", return_value=[]), patch("builtins.print"):
                    self.assertEqual(run.main(args), int(failure))
                    self.assertEqual(set(evaluate.call_args.args[2]), {"short", "silence", *(s["id"] for s in extra)})
                path = sorted((Path(tmp) / "reports").glob("*.json"))[-1]
                return path, json.loads(path.read_text())

            legacy, first = invoke()
            del first["specials"]
            legacy.write_text(json.dumps(first))
            invoke(failure=True)
            base, second = invoke(baseline=legacy)
            self.assertEqual(second["baseline"], legacy.name)
            self.assertIsNone(second["specials"]["baseline"])
            _, new = invoke(matched=False, end=960)
            self.assertEqual(new["baseline"], legacy.name)
            self.assertEqual(new["specials"]["baseline"], base.name)
            self.assertTrue(all(case["changes"] for case in new["specials"]["cases"]))
            self.assertIsNone(invoke(engine="other")[1]["specials"]["baseline"])
            expanded, first_join = invoke(joined=True, baseline=base)
            self.assertEqual(first_join["specials"]["baseline"], base.name)
            self.assertTrue(first_join["specials"]["cases"][-1]["new"])
            _, second_join = invoke(joined=True)
            self.assertEqual(second_join["specials"]["baseline"], expanded.name)
            self.assertFalse(second_join["specials"]["cases"][-1]["new"])

    def test_history_and_failures(self):
        samples = run.select("quick")[:2]
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            paths = [work / s["file"] for s in samples]
            for p in paths:
                p.write_bytes(b"recording")
            health = dict(status="ready", mode="standard", device="cuda", model_size="1.7b",
                          capabilities=dict(offline_api=True, word_timestamps=False, speaker_labels=False))
            text = "one"
            fail = None
            posts = []

            def reply(req):
                if req.url.path == "/v2/health":
                    return httpx.Response(200, json=health)
                self.assertEqual((req.method, req.url.path), ("POST", "/v2/asr/sync"))
                posts.append(req.content)
                if fail and len(posts) % 3 == 2:
                    return httpx.Response(fail, json={"detail": "failed"})
                return httpx.Response(200, json=dict(
                    full_text=text, segments=[dict(text=text, start=0, end=1)]))

            def invoke(*arguments):
                client = httpx.Client(transport=httpx.MockTransport(reply), base_url="http://asr")
                with patch.object(run, "select", side_effect=[samples, []]), patch.object(
                        run, "prepare", return_value=paths), patch.object(run.httpx, "Client", return_value=client), \
                        patch.object(run.specials, "evaluate", return_value=dict(context={}, cases=[], skipped=[])):
                    return run.main(["--work-dir", tmp, *arguments])

            def latest():
                path = sorted((work / "reports").glob("*.json"))[-1]
                self.assertTrue(path.with_suffix(".md").read_text())
                return path, json.loads(path.read_text())

            fail = 500
            self.assertEqual(invoke(), 1)
            _, broken = latest()
            self.assertEqual(len(posts), 3)
            self.assertTrue(broken["cases"][0]["issues"])
            self.assertFalse(broken["cases"][1]["issues"])
            fail = None
            self.assertEqual(invoke(), 0)
            base, report = latest()
            self.assertIsNone(report["baseline"])
            text = "two"
            self.assertEqual(invoke(), 0)
            _, report = latest()
            self.assertEqual(report["baseline"], base.name)
            self.assertIn("正文", report["cases"][0]["changes"])
            self.assertEqual(invoke("--baseline", str(base)), 0)
            fail = 503
            self.assertEqual(invoke(), 1)
            _, failed = latest()
            self.assertNotIn("delta_s", failed)
            self.assertIsNone(failed["timing"]["rtf"])
            fail = None
            health["device"] = "cpu"
            self.assertEqual(invoke("--baseline", str(base)), 2)
            self.assertEqual(invoke(), 0)
            self.assertIsNone(latest()[1]["baseline"])
            self.assertEqual(len(posts), 18)
