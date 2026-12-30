import json
from pathlib import Path
import sys
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE.parents[1] / "asr-service"))
from checks import inspect_result


class ResultChecks(unittest.TestCase):
    def test_archived_s7(self):
        archive = BASE / "s7-acceptance"
        samples = json.loads((archive / "samples.json").read_text())
        results = json.loads((archive / "sync.json").read_text())["samples"]
        for name, sample in samples.items():
            with self.subTest(name=name):
                sample.update(source="s7", id=name)
                result = results[name]["result"]
                self.assertEqual(inspect_result(sample, result, words=True, diarize=True), [])

    def test_content_and_time(self):
        sample = dict(source="short", id="any", seconds=2)
        first = dict(start=0, end=1, text="这是")
        second = dict(start=1, end=2, text="录音。")
        good = dict(segments=[first, second], full_text="这是 录音。")
        self.assertEqual(inspect_result(sample, good, words=False, diarize=False), [])
        with self.assertRaises(ValueError):
            inspect_result(sample, dict(good, warnings=[1]), words=False, diarize=False)
        failures = [
            dict(full_text="", segments=[]),
            dict(good, full_text="这是"),
            dict(good, warnings=["asr"]),
            dict(good, warnings=["language", "language"]),
            dict(good, segments=[first, second, dict(second, text="[识别失败]", start=2)]),
        ]
        for change in (dict(start=0.9), dict(end=2.01), dict(end=float("nan")), dict(words=[]),
                       dict(speaker="A")):
            failures.append(dict(good, segments=[first, dict(second, **change)]))
        for bad in failures:
            with self.subTest(result=bad):
                self.assertTrue(inspect_result(sample, bad, words=False, diarize=False))
        for name in ("noise", "silence"):
            quiet = dict(sample, source="s7", id=name)
            self.assertTrue(inspect_result(quiet, good, words=False, diarize=False))

    def test_optional_fields(self):
        sample = dict(source="short", id="any", seconds=2)
        segment = dict(start=0, end=1, text="Hello!")
        result = dict(full_text="Hello!", segments=[segment])
        self.assertEqual(len(inspect_result(sample, result, words=True, diarize=True)), 2)
        zero = dict(full_text="Hi! Hello!", speakers=["A"],
                    segments=[dict(text="Hi!", start=0, end=0), dict(segment, speaker="A")])
        self.assertEqual(inspect_result(sample, zero, words=False, diarize=True), [])
        result["warnings"] = ["diarize", "with_words"]
        self.assertEqual(inspect_result(sample, result, words=True, diarize=True), [])
        result.pop("warnings")
        result["speakers"] = ["A"]
        segment.update(speaker="A", words=[dict(start=0.1, end=0.8, text="Hello")])
        self.assertEqual(inspect_result(sample, result, words=True, diarize=True), [])
        dialogue = dict(sample, source="s7", id="zh-dialogue")
        self.assertTrue(inspect_result(dialogue, result, words=True, diarize=True))
        for change in (dict(text="Hell"), dict(end=1.1)):
            with self.subTest(change=change):
                word = dict(segment["words"][0], **change)
                bad = dict(result, segments=[dict(segment, words=[word])])
                self.assertTrue(inspect_result(sample, bad, words=True, diarize=True))
