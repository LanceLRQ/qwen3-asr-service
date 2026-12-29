"""用 S1 对话检查 FSMN 两种尾静音的独立与交错边界，以及离线检测复位。"""
import json
from pathlib import Path
import sys

import soundfile as sf

from app.engines.vad_engine import VADEngine


def run(vad, wav, thresholds):
    sessions = {ms: vad.create_session(chunk_ms=200, max_end_silence_ms=ms) for ms in thresholds}
    events = {ms: [] for ms in sessions}
    for i in range(0, len(wav), 3200):
        for ms, session in sessions.items():
            events[ms].extend(session.feed(wav[i:i + 3200]))
    for ms, session in sessions.items():
        events[ms].extend(session.flush())
        assert not session.flush()
        session.close()
    return events


if __name__ == "__main__":
    source, output = sys.argv[1:]
    wav, rate = sf.read(source, dtype="float32")
    assert rate == 16000
    vad = VADEngine()
    vad.load()
    before = vad.detect(source)
    isolated = {ms: run(vad, wav, [ms])[ms] for ms in (300, 1500)}
    interleaved = run(vad, wav, isolated)
    after = vad.detect(source)
    vad.unload()
    Path(output).write_text(json.dumps(dict(before=before, isolated=isolated,
                                            interleaved=interleaved, after=after), indent=2) + "\n")
    assert before == after and before
    assert isolated == interleaved and isolated[300] != isolated[1500]
