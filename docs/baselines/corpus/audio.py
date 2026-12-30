"""按清单准备回归音频。只在首次使用或摘要不符时联网。"""
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import httpx
import numpy as np
import soundfile as sf


BASE = Path(__file__).resolve().parents[1]


def _get(http, url, **kwargs):
    for attempt in range(4):
        delay = 2 ** attempt
        try:
            response = http.get(url, **kwargs)
        except httpx.RequestError as exc:
            reason = type(exc).__name__
        else:
            if response.is_success:
                return response
            status = response.status_code
            reason = f"HTTP {status}"
            if status == 429:
                retry = response.headers.get("Retry-After", "")
                delay = int(retry) if retry.isdigit() else 30
            elif status < 500:
                break
        if attempt < 3:
            time.sleep(delay)
    # 签名链接会出现在 httpx 的异常详情里。
    raise RuntimeError(f"下载失败，{reason}，请重新运行以继续准备剩余样本")


def _cam(http, source, path):
    local = BASE.parents[1] / "asr-service/models/speaker/campplus/examples" / path.name
    base = f"https://modelscope.cn/models/{source['dataset']}/resolve/{source['revision']}/examples"
    path.write_bytes(local.read_bytes() if local.is_file() else _get(http, f"{base}/{path.name}").content)


def _s7(http, work, cam, ready):
    # S7 与身份对照共用原声。优先使用已校验的专项缓存。
    for key in ("1_a", "1_b", "2_a"):
        name = f"speaker{key}_cn_16k.wav"
        if name in ready:
            (work / name).write_bytes(ready[name].read_bytes())
        else:
            _cam(http, cam, work / name)
    for stage, args in [("s1-standard-gpu", [work]), ("s7-acceptance", [work, work])]:
        subprocess.run([sys.executable, BASE / stage / "samples.py", *args],
                       check=True, stdout=subprocess.DEVNULL)


def _download(http, sample, source, path):
    base = f"https://huggingface.co/datasets/{source['dataset']}/resolve/{source['revision']}"
    if sample["source"] == "vcb":
        path.write_bytes(_get(http, f"{base}/{sample['audio']}").content)
    elif sample["source"] == "multitalk":
        tracks = []
        for track in sample["tracks"]:
            # 此会议的四份 FLAC 前 6 MiB 均覆盖目标时段。右声道已混入其他三人。
            response = _get(http, f"{base}/{track['audio']}", headers={"Range": "bytes=0-6291455"})
            data, rate = sf.read(io.BytesIO(response.content), frames=sample["frames"], dtype="int16")
            if rate != 16000 or data.shape != (sample["frames"], 2):
                raise ValueError(f"会议录音格式或时长不符，{track['audio']}")
            tracks.append(data[:, 0])
        pcm = np.rint(np.mean(tracks, axis=0)).astype("<i2")
        if hashlib.sha256(pcm.tobytes()).hexdigest() != sample["pcm_s16le_sha256"]:
            raise ValueError("会议混音 PCM SHA-256 不符")
        sf.write(path, pcm, 16000, subtype="PCM_16")
    else:
        response = _get(http, "https://datasets-server.huggingface.co/rows", params=dict(
            dataset=source["dataset"], config=sample["config"], split=source["split"],
            offset=sample["row"], length=1))
        rows = response.json()["rows"]
        if (response.headers.get("x-revision") != source["revision"] or not rows
                or rows[0]["row"][source["id_field"]] != sample["id"]):
            raise ValueError(f"数据版本或样本 ID 已变化，请核对清单，{sample['id']}")
        url = rows[0]["row"]["audio"][0]["src"]
        path.write_bytes(_get(http, url).content)


def prepare(samples: list[dict], sources: dict, cache: Path) -> list[Path]:
    cache.mkdir(parents=True, exist_ok=True)
    paths = [cache / (f"{s['case']:03d}.wav" if "case" in s else s["file"]) for s in samples]
    ready = {p.name: p for s, p in zip(samples, paths)
             if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == s["sha256"]}
    pending = [(s, p) for s, p in zip(samples, paths) if p.name not in ready]
    if not pending:
        return paths
    with (tempfile.TemporaryDirectory(dir=cache) as directory,
          httpx.Client(timeout=60, follow_redirects=True) as http):
        work = Path(directory)
        if any(s["source"] == "s7" for s, _ in pending):
            _s7(http, work, sources["cam"], ready)
        for sample, path in pending:
            print(f"准备样本 {path.name}", file=sys.stderr, flush=True)
            staged = work / sample.get("file", path.name)
            source = sample["source"]
            if source == "cam":
                if not staged.is_file():
                    _cam(http, sources[source], staged)
            elif source == "esc10":
                repo = sources[source]
                url = f"https://raw.githubusercontent.com/{repo['dataset']}/{repo['revision']}/audio/{path.name}"
                staged.write_bytes(_get(http, url).content)
            elif source != "s7":
                _download(http, sample, sources[source], staged)
            if hashlib.sha256(staged.read_bytes()).hexdigest() != sample["sha256"]:
                raise ValueError(f"样本 SHA-256 不符，{path.name}")
            staged.replace(path)
    return paths
