"""S6：逐块复用原生结果，只有缺项才执行辅助推理。"""
from shutil import copyfile
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.engines.remote_asr_engine import RemoteASREngine
from app.pipeline import asr_pipeline as pipeline


@pytest.fixture
def pipe(monkeypatch):
    monkeypatch.setattr(pipeline, "convert_to_wav", copyfile)
    monkeypatch.setattr(pipeline.cfg, "MAX_SEGMENT_DURATION", 1)
    engine = RemoteASREngine("http://upstream", "model", None, 1, word_timestamps=True)
    engine._request = Mock()
    vad = SimpleNamespace(detect=lambda _: [(500, 1500), (2500, 3500)])
    return pipeline.ASRPipeline(engine, vad)


@pytest.mark.parametrize("hint,detected,expected", [
    ("yue", None, None), ("Cantonese", "en", "English"),
])
def test_remote_unforwardable_language_warns_once(pipe, make_wav, hint, detected, expected):
    pipe.asr._request.return_value = {"text": "hello", "language": detected}
    result = pipe.run(make_wav(4), language=hint, options={"with_words": False})
    assert len(pipe.asr._request.call_args_list) == 2
    assert all("language" not in call.kwargs["data"] for call in pipe.asr._request.call_args_list)
    assert result["warnings"] == ["language"]
    assert result["language"] == expected


def word(text, start=0.1, end=0.4):
    return {"word": text, "start": start, "end": end}


@pytest.mark.parametrize("invalid", [
    None, [word("blue", 0.4, 0.6), word("train")], [word("blue train", end=1.2)],
    [word("train blue")], [word("blue")], [word("blue train", start=-0.2)],
])
def test_repair_only_invalid_block(pipe, make_wav, invalid):
    pipe.asr._request.side_effect = [
        {"text": "hello.", "words": [word("hello")]},
        {"text": "language Chinese<asr_text>blue train", "language": "en-US", "words": invalid},
    ]
    pipe.aligner = Mock()
    pipe.aligner.align.return_value = [{"text": "blue train", "start": 0.2, "end": 0.9}]
    pipe.punc = SimpleNamespace(restore=Mock(return_value="blue train."))
    result = pipe.run(make_wav(4), language="French", options={"with_words": True})
    assert pipe.asr._request.call_count == 2
    pipe.punc.restore.assert_called_once_with("blue train")
    pipe.aligner.align.assert_called_once()
    assert pipe.aligner.align.call_args.args[1:] == ("blue train.", "English")
    assert result["language"] == "English"
    assert "warnings" not in result
    assert [s["words"] for s in result["segments"]] == [
        [{"text": "hello", "start": 0.6, "end": 0.9}],
        [{"text": "blue train", "start": 2.7, "end": 3.4}]]


@pytest.mark.parametrize("hint,prefix,expected", [
    (None, "", None), ("zh", "", "Chinese"),
    ("zh", "language English<asr_text>", "English"), (None, "language Unknown<asr_text>", None),
])
def test_language_fallback_and_partial_success(pipe, make_wav, hint, prefix, expected):
    pipe.asr._request.side_effect = [
        {"text": "one", "words": [word("one")]},
        {"text": prefix + "two", "language": "unknown"},
    ]
    pipe.aligner = Mock()
    pipe.aligner.align.return_value = [{"text": "two", "start": 0.2, "end": 0.9}]
    result = pipe.run(make_wav(4), language=hint, options={"with_words": True})
    assert result["full_text"] == "one two"
    first, second = result["segments"]
    assert first["words"][0]["start"] == 0.6
    if expected:
        pipe.aligner.align.assert_called_once()
        assert pipe.aligner.align.call_args.args[-1] == expected
        assert second["words"][0]["start"] == 2.7
        assert "warnings" not in result
    else:
        pipe.aligner.align.assert_not_called()
        assert "words" not in second
        assert result["warnings"] == ["with_words"]


@pytest.mark.parametrize("configured,requested", [(True, False), (False, True), (False, False)])
def test_unsolicited_native_words_and_opt_out(pipe, make_wav, configured, requested):
    pipe.asr = RemoteASREngine("http://upstream", "model", None, 1, word_timestamps=configured)
    pipe.asr._request = Mock(return_value={"text": "one", "words": [word("one")]})
    pipe.aligner = Mock()
    pipe.asr.transcribe = Mock(wraps=pipe.asr.transcribe)
    result = pipe.run(make_wav(4), language="en", options={"with_words": requested})
    assert pipe.asr.transcribe.call_args.kwargs.get("with_words", True) is requested
    assert all(call.kwargs["data"] == {"model": "model", "language": "en"}
               for call in pipe.asr._request.call_args_list)
    pipe.aligner.align.assert_not_called()
    assert all(("words" in seg) is requested for seg in result["segments"])
    assert "warnings" not in result


@pytest.mark.parametrize("native,bare,complete", [
    ("他说：“到了！”", "约3.14元", "约3.14元。"),
    ('He said “Go.”', "It costs 3.14", "It costs 3.14."),
])
@pytest.mark.parametrize("mode", ["native", "bare", "mixed", "off", "failure", "unchanged"])
def test_punctuation_by_chunk(pipe, make_wav, native, bare, complete, mode):
    source = [native if mode != "bare" else bare, native if mode == "native" else bare]
    pipe.asr._request.side_effect = [{"text": text} for text in source]
    restore = Mock(return_value=bare if mode == "unchanged" else complete)
    if mode == "failure":
        restore.side_effect = RuntimeError("private")
    pipe.punc = SimpleNamespace(restore=restore)
    result = pipe.run(make_wav(4), options={"with_words": False, "with_punc": mode != "off"})
    assert [c.args[0] for c in restore.call_args_list] == (
        [] if mode == "off" else [s for s in source if s == bare])
    expected = [complete if mode in ("bare", "mixed") and t == bare else t for t in source]
    assert [s["text"] for s in result["segments"]] == expected
    assert result["full_text"] == "".join(expected)
    assert result.get("warnings", []) == (["with_punc"] if mode in ("off", "failure", "unchanged") else [])


def test_native_punctuation_needs_no_component(pipe, make_wav):
    pipe.asr._request.return_value = {"text": "Really?! “Yes.”"}
    result = pipe.run(make_wav(4), options={"with_punc": True, "with_words": False})
    assert [s["text"] for s in result["segments"]] == ["Really?!", " “Yes.”"] * 2
    assert "warnings" not in result


@pytest.mark.parametrize("text", ['She said "go".', "She said “go.”", "好的。』", "价格为3.14。"])
def test_quoted_sentence_skips_auxiliary(pipe, make_wav, text):
    pipe.asr._request.return_value = {"text": text}
    pipe.punc = Mock()
    result = pipe.run(make_wav(4), options={"with_punc": True, "with_words": False})
    pipe.punc.restore.assert_not_called()
    assert "warnings" not in result and result["full_text"] == text * 2


@pytest.mark.parametrize("invalid", ["", "。", "票价314元。", "错句。"])
def test_bad_punctuation_cannot_overwrite_transcript(pipe, make_wav, invalid):
    pipe.asr._request.return_value = {"text": "票价3.14元"}
    pipe.punc = Mock()
    pipe.punc.restore.return_value = invalid
    result = pipe.run(make_wav(4), options={"with_punc": True, "with_words": False})
    assert result["warnings"] == ["with_punc"]
    assert result["full_text"] == "票价3.14元票价3.14元"


@pytest.mark.parametrize("text,warning", [("Stop, please", True), ("等等，别走", True), ("3.14", False)])
def test_disabled_remote_keeps_internal_punctuation(pipe, make_wav, text, warning):
    pipe.asr._request.return_value = {"text": text}
    result = pipe.run(make_wav(4), options={"with_punc": False, "with_words": False})
    assert all(seg["text"] == text for seg in result["segments"])
    assert result.get("warnings", []) == (["with_punc"] if warning else [])
