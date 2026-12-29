"""核验 S1 WAV，利用本地 CAM++ 示例生成中文对照。只输出清单，不上传音频。"""
import hashlib
import json
from pathlib import Path
import sys
import wave

import numpy as np

audio, examples = map(Path, sys.argv[1:])
manifest = json.loads((Path(__file__).parents[1] / "s1-standard-gpu/samples.json").read_text())
for name, sample in manifest.items():
    assert hashlib.sha256((audio / f"{name}.wav").read_bytes()).hexdigest() == sample["sha256"], name

source = {
    "1_a": ("也不容易也是呃五出六进也经历了很多", "5f20ce0ddc378ca3239d3ce864b1142726a46a1221ae553912e4e142045df58b"),
    "1_b": ("充满了营养的一个一个大的作品使得我们能够也跟着成长", "20745dc08a4281894d146140b99b9ef7417ac681119b7f7202f553cdf1a85f65"),
    "2_a": ("嗯其实我觉得人是一个多重的社会属性的动物", "8a6cffa452df32ef10503f7992f22ffcdd7f16c4e0273d13311bc5cdcb13abf4"),
}
rate = 16000


def pcm(path):
    with wave.open(str(path), "rb") as f:
        assert f.getparams()[:3] == (1, 2, rate)
        return np.frombuffer(f.readframes(f.getnframes()), dtype="<i2")


clips = {}
for key, (_, sha256) in source.items():
    path = examples / f"speaker{key}_cn_16k.wav"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sha256, key
    clips[key] = pcm(path)

gap = np.zeros(rate, dtype="<i2")
dialogue = ["1_a", "2_a", "1_b", "2_a"]
for name, order in {"zh-short": ["1_a"], "zh-noise": ["1_b"], "zh-dialogue": dialogue,
                    "zh-long": dialogue * 5}.items():
    frames = [gap]
    turns = []
    offset = rate
    for key in order:
        clip = clips[key]
        if name == "zh-noise":
            noise = pcm(audio / "noise.wav")[:len(clip)].astype(float)
            # 整条原录音的 RMS，按 12 dB 信噪比叠加 S1 噪声。
            noise *= np.linalg.norm(clip.astype(float)) / np.linalg.norm(noise) / (10 ** (12 / 20))
            clip = np.rint(clip + noise).clip(-32768, 32767).astype("<i2")
        frames.extend([clip, gap])
        turns.append(dict(start=offset / rate, end=(offset + len(clip)) / rate,
                          voice=key[0], text=source[key][0], clip=key))
        offset += len(clip) + rate
    path = audio / f"{name}.wav"
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        f.writeframes(np.concatenate(frames).astype("<i2").tobytes())
    manifest[name] = dict(seconds=offset / rate, turns=turns,
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest())
print(json.dumps(manifest, indent=2, ensure_ascii=False))
