"""同一组合法词时间经过各后端的分段和最终校验后须完整保留。"""
from types import SimpleNamespace

import pytest

from app.engines.asr_result import ASRResult, BackendCapabilities, WordTime
from app.engines.remote_asr_engine import RemoteASREngine
from app.pipeline.asr_pipeline import ASRPipeline
from app.runtime.vllm_offline import run_vllm_offline


@pytest.mark.parametrize("mode", ["standard", "remote", "vllm"])
@pytest.mark.parametrize("limit", [1, 2, 5, 30])
@pytest.mark.parametrize("text,tokens", [
    ("其实，我觉得这句话需要分段。", ["其实", "我", "觉得", "这句话", "需要", "分段"]),
    ("At 3,000 feet above the sea.", ["At", "3,000", "feet", "above", "the", "sea"]),
])
def test_segment_limit_keeps_word_times(make_wav, mode, limit, text, tokens):
    # 语速不均匀，保留逗号、数字和空格。单词自身超过上限也不能截断。
    times = [(.1, .4), (.5, .7), (.8, 1.2), (1.3, 2.6), (2.7, 3.4), (3.6, 4.8)]
    words = tuple(WordTime(t, *span) for t, span in zip(tokens, times))
    engine = SimpleNamespace(capabilities=BackendCapabilities(word_timestamps=True),
                             transcribe=lambda **kw: ASRResult(text, words=words))
    source = make_wav(5)
    options = {"max_segment": limit, "with_words": True}
    if mode == "vllm":
        engine.new_speech_detector = lambda: lambda pcm: True
        engine.transcribe = lambda audio, **kw: ASRResult(text, words=words)
        result = run_vllm_offline(engine, source, options=options)
    else:
        if mode == "remote":
            engine = RemoteASREngine("http://upstream.invalid/v1", "asr", None, 5, word_timestamps=True)
            engine._request = lambda *a, **kw: {"text": text, "words": [
                {"word": w.text, "start": w.start, "end": w.end} for w in words]}
        vad = SimpleNamespace(detect=lambda _: [(0, 5000)])
        result = ASRPipeline(engine, vad).run(source, options=options)
    segments = result["segments"]
    assert result["full_text"] == "".join(s["text"] for s in segments) == text
    assert not result.get("warnings")
    assert [w for s in segments for w in s["words"]] == [vars(w) for w in words]
    for seg in segments:
        assert seg["start"] == seg["words"][0]["start"]
        assert seg["end"] == seg["words"][-1]["end"]
        assert seg["end"] - seg["start"] <= limit or len(seg["words"]) == 1
