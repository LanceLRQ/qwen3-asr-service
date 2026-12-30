"""对同一段英文，对照远端 ASR、VAD 与标点恢复。两个上游均在回环地址。"""
import json
from pathlib import Path
import sys
from unittest.mock import Mock

from app import config
from app.engines.punc_engine import PuncEngine
from app.engines.remote_asr_engine import RemoteASREngine
from app.engines.vad_engine import VADEngine
from app.pipeline.asr_pipeline import ASRPipeline
from app.pipeline.sentence_segmenter import has_sentence_punctuation
from app.runtime.energy_vad import EnergyVAD


def main(path, output):
    config.MAX_SEGMENT_DURATION = 5
    fsmn, energy, punc = VADEngine(), EnergyVAD(), PuncEngine()
    fsmn.load()
    punc.load()
    records = []
    for model, port, vad, restore in (
        ("qwen3-asr", 18764, fsmn, True),
        ("pocketsphinx-en-us", 18841, fsmn, True),
        ("pocketsphinx-en-us", 18841, energy, True),
        ("pocketsphinx-en-us", 18841, energy, False),
    ):
        engine = RemoteASREngine(f"http://127.0.0.1:{port}/v1", model, None, 30)
        engine.load()
        asr = Mock(wraps=engine.transcribe)
        engine.transcribe = asr
        detector = Mock(wraps=vad)
        restorer = Mock(wraps=punc) if restore else None
        pipe = ASRPipeline(engine, detector, restorer)
        result = pipe.run(path, language="English",
                          options={"with_punc": True, "with_words": False, "diarize": False})
        calls = restorer.restore.call_count if restorer else 0
        record = dict(model=model, vad=vad.source, restore=restore, vad_calls=detector.detect.call_count,
                      asr_calls=asr.call_count, restore_calls=calls, warnings=result.get("warnings", []),
                      text=result["full_text"], segments=len(result["segments"]))
        print(record, flush=True)
        records.append(record)
        output.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n")
        assert record["vad_calls"] == 1 and asr.call_count and record["text"]
        assert all(isinstance(s["start"], float) and s["end"] >= s["start"] and "words" not in s
                   for s in result["segments"])
        if model == "qwen3-asr":
            assert not calls and not record["warnings"]
        elif restore:
            assert calls == asr.call_count
            assert all(has_sentence_punctuation(s["text"]) for s in result["segments"])
            assert not record["warnings"]
        else:
            assert not calls and record["warnings"] == ["with_punc"]
    punc.unload()
    fsmn.unload()


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
