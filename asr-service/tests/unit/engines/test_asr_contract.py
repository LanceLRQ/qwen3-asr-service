from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.engines.qwen_asr_engine import QwenASREngine
from app.engines.remote_asr_engine import RemoteASREngine
from app.engines.vllm_asr_engine import VLLMASREngine


@pytest.mark.parametrize("vllm", [False, True])
@pytest.mark.parametrize("failure", ["missing", "partial", "asr", None])
def test_optional_aligner_load_is_isolated(monkeypatch, tmp_path, vllm, failure):
    import qwen_asr
    from app import config
    from app.utils import model_manager

    if vllm:
        monkeypatch.setattr("app.engines.vllm_asr_engine.load_speech_model", Mock())

    monkeypatch.setattr(model_manager, "MODEL_SOURCE", "manual")
    monkeypatch.setitem(config.MODEL_LOCAL_MAP, "asr_0.6b", str(tmp_path))
    monkeypatch.setitem(config.MODEL_LOCAL_MAP, "aligner", str(tmp_path / "align"))
    (tmp_path / "config.json").touch()
    if failure != "missing":
        (tmp_path / "align").mkdir()
        (tmp_path / "align/config.json").touch()

    def load_alignment(path, **kwargs):
        if failure == "partial":
            raise OSError("missing model.safetensors")
        return SimpleNamespace(get_supported_languages=lambda: ["english"])

    def load_asr(**kwargs):
        if failure == "asr":
            raise RuntimeError("ASR failed")
        # 复现 qwen-asr 联合构造时在主模型之后加载对齐器的顺序。
        model = Mock(forced_aligner=None)
        if kwargs.get("forced_aligner"):
            model.forced_aligner = load_alignment(kwargs["forced_aligner"])
        model.transcribe.return_value = [SimpleNamespace(text="Hi", language="English", time_stamps=None)]
        return model

    constructor = Mock(side_effect=load_asr)
    monkeypatch.setattr(qwen_asr.Qwen3ASRModel, "LLM" if vllm else "from_pretrained", constructor)
    monkeypatch.setattr(qwen_asr.Qwen3ForcedAligner, "from_pretrained", load_alignment)
    engine = VLLMASREngine(align_device="cpu") if vllm else QwenASREngine(device="cpu")
    if failure == "asr":
        with pytest.raises(RuntimeError, match="ASR failed"):
            engine.load()
        assert not engine.is_loaded
    else:
        engine.load()
        enabled = failure is None
        assert engine.is_loaded and engine.capabilities.word_timestamps is enabled
        assert engine.align_enabled is enabled
        assert (engine.aligner is not None) is enabled
        assert engine.transcribe("input.wav", with_words=True).text == "Hi"
        assert engine._model.transcribe.call_args.kwargs["return_time_stamps"] is enabled
    constructor.assert_called_once()


@pytest.mark.parametrize("remote", [False, True])
@pytest.mark.parametrize("text,language", [("", None), ("hello", None), ("hello", "English")])
def test_file_result(tmp_path, remote, text, language):
    path = str(tmp_path / "chunk.wav")
    (tmp_path / "chunk.wav").touch()
    if remote:
        engine = RemoteASREngine("http://upstream", "model", None, 1)
        prefix = f"language {language}<asr_text>" if language else ""
        engine._request = Mock(return_value={"text": prefix + text})
    else:
        engine = QwenASREngine(enable_align=False)
        engine._model = Mock()
        engine._model.transcribe.return_value = [
            SimpleNamespace(text=text, language=language, time_stamps=None)
        ] if text else []
    result = engine.transcribe(path)
    assert (result.text, result.language, result.words, result.chunk_id) == (text, language, None, path)
    assert engine.capabilities.batch is (not remote)


@pytest.mark.parametrize("raw,language,text", [
    ("language English<asr_text> Hi ", "English", "Hi"),
    ("language None<asr_text>Hello", None, "Hello"),
    (" 一句 ", None, "一句"),
])
def test_openvino_array_preserves_detected_language(raw, language, text):
    import numpy as np
    from app.engines.openvino_asr_engine import OpenVINOASREngine

    engine = OpenVINOASREngine()
    engine._processor = Mock()
    engine._processor.prepare.return_value = (None, None)
    engine._infer = Mock(return_value=raw)
    result = engine.transcribe_array(np.zeros(16), chunk_id="segment")
    assert (result.text, result.language, result.chunk_id) == (text, language, "segment")


@pytest.mark.parametrize("remote", [False, True])
def test_two_chunk_coordinates(remote, tmp_path):
    from app.pipeline.asr_pipeline import ASRPipeline

    chunks = []
    for i, offset in enumerate((0.5, 3.0)):
        path = tmp_path / f"{i}.wav"
        path.touch()
        chunks.append({"path": str(path), "offset_sec": offset, "duration_sec": 1.0})
    if remote:
        engine = RemoteASREngine("http://upstream", "model", None, 1)
        engine._request = Mock(side_effect=[{"text": "one"}, {"text": "two"}])
        transcribe = ASRPipeline(engine, None)._transcribe_sequential
    else:
        engine = QwenASREngine(enable_align=True)
        engine._model = Mock()
        items = []
        for text in ("one", "two"):
            word = SimpleNamespace(text=text, start_time=0.1, end_time=0.8)
            items.append(SimpleNamespace(text=text, language="", time_stamps=SimpleNamespace(items=[word])))
        engine._model.transcribe.return_value = items
        transcribe = ASRPipeline(engine, None)._transcribe_batched
    segments = transcribe(chunks, 2, None, None, None)
    assert [(s["text"], s["start"], s["end"]) for s in segments] == [
        ("one", 0.5, 1.5), ("two", 3.0, 4.0),
    ]
    if remote:
        assert all("words" not in s for s in segments)
    else:
        assert [s["words"] for s in segments] == [
            [{"text": "one", "start": 0.6, "end": 1.3}],
            [{"text": "two", "start": 3.1, "end": 3.8}],
        ]


def test_vllm_offline_aligned_result():
    from app.engines.asr_result import ASRResult, WordTime

    engine = VLLMASREngine(enable_align=True)
    engine._model = Mock()
    word = SimpleNamespace(text="hi", start_time=0.25, end_time=0.5)
    engine._model.transcribe.return_value = [
        SimpleNamespace(text="hi", language="English", time_stamps=SimpleNamespace(items=[word]))
    ]
    result = engine.transcribe("input.wav", with_words=True)
    assert result == ASRResult("hi", "English", (WordTime("hi", 0.25, 0.5),), "input.wav")
    assert engine.capabilities.realtime_incremental and not engine.capabilities.batch


def test_verbose_words_request_and_response(make_wav):
    import json
    from pathlib import Path
    import numpy as np

    source = Path(__file__).resolve().parents[4] / "docs/baselines/s6-capabilities/verbose.json"
    payload = json.loads(source.read_text())
    engine = RemoteASREngine("http://upstream", "model", None, 1, word_timestamps=True)
    engine._request = Mock(return_value=payload)
    assert engine.align_enabled == engine.capabilities.word_timestamps is True
    result = engine.transcribe(make_wav())
    assert engine._request.call_args.kwargs["data"] == {
        "model": "model", "response_format": "verbose_json", "timestamp_granularities[]": "word"}
    assert result.language == "English"
    assert [(w.text, w.start, w.end) for w in result.words] == [
        (item["word"], item["start"], item["end"]) for item in payload["words"]]
    assert engine.transcribe_array(np.zeros(16000), 16000).words is None
    assert engine._request.call_args.kwargs["data"] == {"model": "model"}


@pytest.mark.parametrize("bad", [
    {"word": "b", "start_ms": 400, "end_ms": 600},
    {"text": "b", "start": 0.4, "end": 0.6},
    *[{"word": "b", "start": v, "end": 0.6} for v in (None, False, "0.4", float("nan"), float("inf"))],
    {"word": "  ", "start": 0.4, "end": 0.6}, None,
])
def test_bad_word_discards_block_timing_only(make_wav, bad):
    engine = RemoteASREngine("http://upstream", "model", None, 1)
    engine._request = Mock(return_value={"text": "a b", "language": "en",
                                         "words": [{"word": "a", "start": 0, "end": 0.3}, bad]})
    result = engine.transcribe(make_wav())
    assert (result.text, result.language, result.words) == ("a b", "English", None)
