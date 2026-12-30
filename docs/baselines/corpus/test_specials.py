import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import httpx
import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "asr-service"))
import specials


class SpecialCases(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.paths = {}
        for name in "1_b 1_a 2_a dog rain sneeze helicopter short silence cry chainsaw 066 014 016".split():
            path = Path(folder.name) / f"{name}.wav"
            sf.write(path, np.zeros(62800 if name == "short" else 80000), 16000)
            self.paths[name] = path

    def test_remote_events_and_scene_control(self):
        def reply(req):
            self.assertEqual(req.url.path, "/v2/audio/tag")
            if b"dog.wav" in req.content:
                return httpx.Response(503)
            raw = dict(label="A", confidence=0.5, start_ms=0, end_ms=1000)
            events = [raw, dict(raw, label="B")]
            if b"false" in req.content:
                self.assertIn(b"rain.wav", req.content)
                return httpx.Response(200, json=dict(audio_events=events))
            length = 3925 if b"short.wav" in req.content else 5000
            scene = dict(label="music", start_ms=0, end_ms=length, scene_scores={"music": 0.5})
            if b"silence.wav" in req.content:
                events = []
            if b"sneeze.wav" in req.content:
                scene["start_ms"] = 1
            return httpx.Response(200, json=dict(audio_events=events, scene_timeline=[scene]))

        with httpx.Client(base_url="http://test", transport=httpx.MockTransport(reply)) as client:
            off = specials.evaluate(client, {}, self.paths, local=False)
            self.assertEqual((off["cases"], len(off["skipped"])), ([], 3))
            report = specials.evaluate(client, {"audio_tagging": True}, self.paths, local=False)
        self.assertEqual(len(report["skipped"]), 2)
        self.assertEqual(len(report["cases"]), 9)
        rows = {r["id"]: r for r in report["cases"]}
        self.assertEqual({key for key, row in rows.items() if row["issues"]}, {"dog", "sneeze", "silence"})
        self.assertIn("music", rows["silence"]["summary"])
        self.assertIn("全零", rows["silence"]["issues"][0])
        self.assertEqual(rows["rain"]["result"]["audio_events"], rows["rain-no-scene"]["result"]["audio_events"])

    def test_silence_rejects_spurious_events_even_with_a_silent_scene(self):
        client = Mock()
        scene = dict(label="silence", start_ms=0, end_ms=5000, scene_scores={"music": 0.0})
        event = dict(label="Music", start_ms=0, end_ms=960, confidence=0.9)
        for events in ([], [event]):
            client.post.return_value.raise_for_status.return_value.json.return_value = dict(
                audio_events=events, scene_timeline=[scene])
            row = specials._request(client, "silence", self.paths["silence"])
            self.assertEqual(bool(row["issues"]), bool(events))

    def test_joined_turns_reject_ghost_speaker(self):
        client = Mock()
        segments = [dict(speaker="A", text="甲"), dict(speaker="B", text="乙")]
        for labels in (["A", "B"], ["A", "B", "C"], ["A"]):
            client.post.return_value.raise_for_status.return_value.json.return_value = dict(
                speakers=labels, segments=segments, full_text="甲乙")
            row = specials.joined_case(client, self.paths)
            self.assertEqual(bool(row["issues"]), len(labels) != 2)

    def test_short_turns_use_the_same_route_and_require_both_capabilities(self):
        for key, value in [("1_a", 1), ("2_a", 2)]:
            sf.write(self.paths[key], np.full(64000, value, dtype="int16"), 16000)
        client = Mock()
        for cap in ("speaker_labels", "word_timestamps"):
            self.assertFalse(specials.evaluate(client, {cap: True}, self.paths, local=False)["cases"])
        client.post.assert_not_called()
        a = dict(text="甲", start=0, end=4)
        b = dict(text="乙", start=4, end=4.75)
        client.post.return_value.raise_for_status.return_value.json.return_value = dict(
            full_text="甲乙", speakers=["A", "B"],
            segments=[dict(a, words=[a], speaker="A"), dict(b, words=[b], speaker="B")])
        caps = dict(speaker_labels=True, word_timestamps=True)
        rows = specials.evaluate(client, caps, self.paths, local=False)["cases"]
        expected = {"cam-joined": 48000, "cam-tail-short": 12000, "cam-tail-grid": 16000}
        self.assertCountEqual([r["id"] for r in rows], expected)
        for row, call in zip(rows, client.post.call_args_list, strict=True):
            self.assertEqual(row["issues"], [])
            self.assertEqual(call.args, ("/v2/asr/sync",))
            self.assertEqual(call.kwargs["data"], dict(language="zh", with_words=True, diarize=True, max_segment=5))
            pcm, rate = sf.read(io.BytesIO(call.kwargs["files"]["file"][1]), dtype="int16")
            self.assertEqual(rate, 16000)
            np.testing.assert_array_equal(pcm, np.repeat([1, 2], [64000, expected[row["id"]]]))

    def test_short_turns_reject_merged_speakers_and_lost_or_invalid_words(self):
        client = Mock()
        a = dict(text="甲", start=0, end=5)
        b = dict(text="乙", start=5, end=5.7)
        first = dict(a, speaker="A", words=[a])
        second = dict(b, speaker="B", words=[b])
        for tail, warnings in [(dict(second, speaker="A"), []), (dict(b, speaker="B"), []),
                               (second, ["with_words"]), (dict(second, words=[dict(b, end=5.72)]), []),
                               (dict(second, text="乙丙"), [])]:
            client.post.return_value.raise_for_status.return_value.json.return_value = dict(
                full_text="甲" + tail["text"], speakers=["A"] if tail["speaker"] == "A" else ["A", "B"],
                segments=[first, tail], warnings=warnings)
            rows = specials.evaluate(client, dict(speaker_labels=True, word_timestamps=True),
                                     self.paths, local=False)["cases"]
            self.assertEqual({r["id"] for r in rows if r["issues"] and r["id"] != "cam-joined"},
                             {"cam-tail-short", "cam-tail-grid"})

    def test_event_errors(self):
        paths = {k: v for k, v in self.paths.items() if k not in {"cry", "chainsaw"}}
        event = dict(start_ms=0, end_ms=5000, label="rain", confidence=1)
        invalid = [dict(event, label=" "), event, dict(event, confidence=-0.01), dict(event, confidence=1.1),
                   dict(event, end_ms=3926), dict(event, end_ms=0)]
        scene = dict(label="other", start_ms=0, end_ms=5000, scene_scores={"other": 0})
        client = Mock()
        client.post.return_value.raise_for_status.return_value.json.side_effect = [
            *[dict(audio_events=[v], scene_timeline=[scene]) for v in invalid], dict(audio_events=[])]
        report = specials.evaluate(client, {"audio_tagging": True}, paths, local=False)
        self.assertEqual(len(report["cases"]), 7)
        self.assertEqual([r["id"] for r in report["cases"] if not r["issues"]], ["rain"])

    def test_identity_mismatch_is_observed_but_invalid_response_fails(self):
        service = Mock()
        service._embed_file.return_value = (np.ones(192), 4, None)
        client = Mock()
        client.post.return_value.raise_for_status.return_value.json.side_effect = [
            dict(matched=False), dict(matched=True, name="A", speaker_id="a" * 32, score=0.6),
            dict(matched=True, name="A", speaker_id="wrong", score=0.7),
            dict(matched=False, name="B")]
        rows = list(specials.speaker_cases(client, service, self.paths))
        self.assertEqual([r["id"] for r in rows], ["cam-same", "cam-other", "aishell-same", "aishell-other"])
        self.assertEqual([bool(r["issues"]) for r in rows], [False, False, True, True])

    def test_local_initialization_errors_are_failures(self):
        with patch.object(specials, "_client", side_effect=RuntimeError("缺少权重")):
            with patch.object(specials, "joined_case", return_value=dict(kind="diarization", issues=[])):
                report = specials.evaluate(None, dict(speaker_labels=True, word_timestamps=True), self.paths, local=True)
        self.assertFalse(report["skipped"])
        self.assertEqual({r["kind"] for r in report["cases"] if r["issues"]}, {"speaker", "event"})
