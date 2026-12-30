import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
import numpy as np
import soundfile as sf

import audio


def clip(samples, fmt="WAV"):
    data = io.BytesIO()
    sf.write(data, np.array(samples, dtype="int16"), 16000, format=fmt)
    return data.getvalue()


class AudioCache(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)

    def prepare(self, samples, sources, handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch.object(httpx, "Client", return_value=client):
            return audio.prepare(samples, sources, self.cache)

    def test_reuses_and_repairs_only_corrupt_item(self):
        wav = clip([0, 1, 2])
        samples = [dict(case=n, source="short", id=str(n), config="ami_cleaned", row=n,
                        sha256=hashlib.sha256(wav).hexdigest()) for n in (3, 1)]
        sources = {"short": dict(dataset="hf/test", revision="a", id_field="id", split="test")}
        rows = []

        def fetch(request):
            if request.url.path == "/rows":
                row = request.url.params["offset"]
                rows.append(row)
                src = "https://example.org/audio.wav?signature=keep"
                return httpx.Response(200, headers={"x-revision": "a"},
                                      json={"rows": [{"row": {"id": row, "audio": [{"src": src}]}}]})
            self.assertEqual(request.url.params["signature"], "keep")
            return httpx.Response(200, content=wav)

        files = self.prepare(samples, sources, fetch)
        self.assertEqual(rows, ["3", "1"])
        self.assertEqual(audio.prepare(samples, sources, self.cache), files)
        self.assertEqual(rows, ["3", "1"])
        files[0].write_bytes(b"truncated")
        self.assertEqual(self.prepare(samples, sources, fetch), files)
        self.assertEqual(rows, ["3", "1", "3"])
        self.assertEqual([f.read_bytes() for f in files], [wav, wav])

    def test_rows_must_match_manifest(self):
        sample = dict(case=7, source="multilingual", config="fleurs_zh", id="record", row=1, sha256="a")
        sources = {"multilingual": dict(dataset="hf/test", revision="a", id_field="file_name", split="test")}
        for revision, identifier in [("b", "record"), ("a", "other")]:
            response = httpx.Response(200, headers={"x-revision": revision},
                                      json={"rows": [{"row": {"file_name": identifier}}]})
            with self.assertRaises(ValueError):
                self.prepare([sample], sources, lambda _: response)
            self.assertEqual(list(self.cache.iterdir()), [])

    def test_specials_share_cam_with_s7_and_repair_only_missing_files(self):
        plan = json.loads(Path(__file__).with_name("samples.json").read_text())
        quick = [s for s in plan["specials"] if s["group"] == "quick"]
        self.assertCountEqual([s["id"] for s in quick], ["1_b", "1_a", "2_a", "dog", "rain", "sneeze", "helicopter"])
        self.assertCountEqual([s["id"] for s in plan["specials"] if s["group"] == "benchmark_extra"],
                              ["cry", "chainsaw"])
        voice = clip([1, 2])
        event = clip([3, 4])
        s7 = dict(case=1, source="s7", file="short.wav", sha256=hashlib.sha256(voice).hexdigest())
        digests = {"cam": s7["sha256"], "esc10": hashlib.sha256(event).hexdigest()}
        samples = [s7] + [dict(s, sha256=digests[s["source"]]) for s in quick]
        fetched = []

        def fetch(request):
            fetched.append(request.url.path.rsplit("/", 1)[-1])
            if request.url.host == "modelscope.cn":
                return httpx.Response(200, content=voice)
            self.assertIn(f'/{plan["sources"]["esc10"]["revision"]}/audio/', request.url.path)
            return httpx.Response(200, content=event)

        def generate(cmd, **kwargs):
            work = cmd[2]
            (work / "short.wav").write_bytes((work / "speaker1_a_cn_16k.wav").read_bytes())

        with patch.object(audio, "BASE", self.cache / "docs/baselines"), patch.object(
                audio.subprocess, "run", side_effect=generate):
            files = self.prepare(samples, plan["sources"], fetch)
            names = [s["file"] for s in quick]
            self.assertEqual([p.name for p in files], ["001.wav", *names])
            self.assertCountEqual(fetched, names)
            fetched.clear()
            self.assertEqual(self.prepare(samples, plan["sources"], fetch), files)
            self.assertEqual(fetched, [])
            files[0].unlink()
            dog = self.cache / "1-100032-A-0.wav"
            dog.write_bytes(b"truncated")
            self.assertEqual(self.prepare(samples, plan["sources"], fetch), files)
            self.assertEqual(fetched, [dog.name])
            self.assertEqual(dog.read_bytes(), event)

    def test_retry_and_bad_digest_never_publishes(self):
        sample = dict(case=4, source="vcb", audio="data/audio/001.wav", sha256="bad")
        responses = iter([httpx.Response(429, headers={"Retry-After": "0"}),
                          httpx.Response(200, content=clip([0, 1]))])
        with self.assertRaisesRegex(ValueError, "SHA"):
            self.prepare([sample], {"vcb": dict(dataset="hf/test", revision="a")}, lambda _: next(responses))
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_meeting_uses_only_left_channels_and_requested_frames(self):
        tracks = [dict(audio=f"{n}.flac") for n in range(4)]
        expected = np.array([2, 6], dtype="<i2").tobytes()
        sample = dict(case=9, source="multitalk", frames=2, tracks=tracks,
                      sha256=hashlib.sha256(clip([2, 6])).hexdigest(),
                      pcm_s16le_sha256=hashlib.sha256(expected).hexdigest())

        def fetch(request):
            n = int(request.url.path.split("/")[-1][0])
            return httpx.Response(206, content=clip([[n, 99], [4 + n, 88], [55, 55]], "FLAC"))

        path, = self.prepare([sample], {"multitalk": dict(dataset="hf/test", revision="a")}, fetch)
        data, rate = sf.read(path, dtype="int16")
        self.assertEqual(rate, 16000)
        self.assertEqual(data.tolist(), [2, 6])
