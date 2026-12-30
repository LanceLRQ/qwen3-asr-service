"""在各步骤返回时触发协作取消，避免依赖线程调度或 sleep。"""
from shutil import copyfile
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from app import config as cfg
from app.engines.asr_result import ASRResult, BackendCapabilities
from app.pipeline import asr_pipeline
from app.runtime import speaker_cluster, vllm_offline
from app.runtime.energy_vad import EnergyVAD
from app.runtime.speaker_service import SpeakerService


def test_cancel_in_first_tag_window_skips_remaining_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(asr_pipeline, "convert_to_wav", copyfile)
    monkeypatch.setattr(cfg, "AUDIO_TAGGING_INTERVAL_MS", 1000)
    engine = SimpleNamespace(capabilities=BackendCapabilities(), transcribe=lambda *a, **k: ASRResult("你好。"))
    vad = SimpleNamespace(detect=lambda path: [(0, 4000)])
    tagger = Mock()
    tagger.predict_window.return_value = SimpleNamespace(top=[], scores={})
    pipe = asr_pipeline.ASRPipeline(engine, vad, tagger=tagger)
    path = tmp_path / "signal.wav"
    sf.write(path, np.full(4 * 16000, 0.1, dtype=np.float32), 16000)
    pipe.run(str(path), cancelled=lambda: tagger.predict_window.called)
    assert tagger.predict_window.call_count == 1


@pytest.mark.parametrize("mode", ["standard", "vllm"])
@pytest.mark.parametrize("stage", ["identify", "audit", "alloc_auto_name"])
def test_cancel_during_lookup_stops_writes_and_next_cluster(monkeypatch, make_wav, mode, stage):
    monkeypatch.setattr(asr_pipeline, "convert_to_wav", copyfile)
    monkeypatch.setattr(vllm_offline, "convert_to_wav", copyfile)
    monkeypatch.setattr(cfg, "SPEAKER_AUTO_ENROLL", True)
    monkeypatch.setattr(cfg, "SPEAKER_AUTO_ENROLL_MIN_SEC", 10)
    store = Mock()
    store.identify.return_value = None
    stop = getattr(store, stage)
    engine = SimpleNamespace(capabilities=BackendCapabilities(), new_speech_detector=lambda: lambda x: True,
                             speech_spans=lambda wav, **kw: [(0, len(wav) // 16)],
                             transcribe=Mock(return_value=ASRResult("你好。")))
    speaker = SimpleNamespace(embed_windows=lambda wav, windows: np.ones((len(windows), 2)))
    monkeypatch.setattr(speaker_cluster, "cluster_offline", lambda embeddings, **kw: [0] * len(embeddings))
    service = SpeakerService(store, None, None)
    monkeypatch.setattr(speaker_cluster.DiarizationResult, "clusters", property(lambda self: [
        {"label": label, "centroid": np.ones(2), "dur_sec": 12.0} for label in ("A", "B")]))
    kwargs = dict(identify_speakers=True, cancelled=lambda: stop.called)
    if mode == "standard":
        vad = SimpleNamespace(detect=lambda path: [(0, 4000)])
        pipe = asr_pipeline.ASRPipeline(engine, vad, speaker_engine=speaker, speaker_service=service)
        pipe.run(make_wav(4), **kwargs)
    else:
        vllm_offline.run_vllm_offline(engine, make_wav(4), speaker_engine=speaker,
                                     speaker_service=service, **kwargs)
    assert stop.called and store.identify.call_count == 1
    assert store.audit.call_count == int(stage != "identify")
    assert store.alloc_auto_name.call_count == int(stage == "alloc_auto_name")
    store.enroll_speaker.assert_not_called()


def test_cancel_before_vote_skips_enrollment(make_wav):
    engine = SimpleNamespace(capabilities=BackendCapabilities(), new_speech_detector=lambda: lambda x: True,
                             speech_spans=lambda wav, **kw: [(0, len(wav) // 16)],
                             transcribe=Mock(return_value=ASRResult("你好。")))
    speaker = SimpleNamespace(embed_windows=lambda wav, windows: np.ones((len(windows), 2)))
    enrollment = SimpleNamespace(map_and_enroll_clusters=Mock(return_value=[]))
    progress = []
    vllm_offline.run_vllm_offline(
        engine, make_wav(), speaker_engine=speaker, speaker_service=enrollment, identify_speakers=True,
        progress_callback=progress.append, cancelled=lambda: .9 in progress)
    assert .9 in progress
    enrollment.map_and_enroll_clusters.assert_not_called()


@pytest.mark.parametrize("stage", ["convert", "vad", "chunk", "forced-chunk"])
def test_cancel_stops_preprocessing(stage, monkeypatch, make_wav):
    source = make_wav(4)
    convert = Mock(wraps=copyfile)
    write = Mock(wraps=asr_pipeline.sf.write)
    monkeypatch.setattr(asr_pipeline, "convert_to_wav", convert)
    monkeypatch.setattr(asr_pipeline.sf, "write", write)
    monkeypatch.setattr(cfg, "MAX_SEGMENT_DURATION", 1)
    monkeypatch.setattr(cfg, "MAX_ASR_CHUNK_DURATION", 1)
    spans = [(0, 4000)] if stage == "forced-chunk" else [(0, 1000), (2000, 3000)]
    vad = SimpleNamespace(detect=Mock(return_value=spans))
    engine = SimpleNamespace(capabilities=BackendCapabilities(), transcribe=Mock())
    pipe = asr_pipeline.ASRPipeline(engine, vad)
    stop = {"convert": convert, "vad": vad.detect}.get(stage, write)
    result = pipe.run(source, cancelled=lambda: stop.called)
    assert result["segments"] == []
    assert vad.detect.call_count == (0 if stage == "convert" else 1)
    assert write.call_count == (1 if stage.endswith("chunk") else 0)
    engine.transcribe.assert_not_called()


@pytest.mark.parametrize("mode,stage", [
    ("standard", "asr"), ("vllm", "asr"), ("vllm", "energy-vad"),
    ("standard", "embedding"), ("vllm", "embedding"),
    ("standard", "clustering"), ("vllm", "clustering"),
])
def test_cancel_does_not_start_next_stage(mode, stage, monkeypatch, make_wav):
    monkeypatch.setattr(asr_pipeline, "convert_to_wav", copyfile)
    monkeypatch.setattr(vllm_offline, "convert_to_wav", copyfile)
    monkeypatch.setattr(cfg, "MAX_SEGMENT_DURATION", 1)
    monkeypatch.setattr(cfg, "VLLM_OFFLINE_CHUNK_SEC", 1)
    # vLLM 先确定换人停顿，再按轮转写。standard 仍在整段识别后分离。
    engine = SimpleNamespace(capabilities=BackendCapabilities(word_timestamps=mode == "vllm"),
                             new_speech_detector=lambda: lambda x: True,
                             split_chunks=Mock(return_value=[]),
                             transcribe=Mock(return_value=ASRResult("你好。")))
    spans = [(0, 1000), (1000, 2000)]
    engine.speech_spans = Mock(return_value=spans)
    vad = SimpleNamespace(detect=Mock(return_value=spans))
    energy = EnergyVAD()
    energy.detect_array = Mock(return_value=spans)
    speaker = SimpleNamespace(embed_windows=Mock(side_effect=lambda wav, windows: np.ones((len(windows), 2))))
    cluster = Mock(side_effect=lambda embeddings, **kw: np.zeros(len(embeddings), dtype=int))
    monkeypatch.setattr(speaker_cluster, "cluster_offline", cluster)
    enrollment = SimpleNamespace(map_and_enroll_clusters=Mock(return_value=[]))
    stop = {"asr": engine.transcribe, "energy-vad": energy.detect_array,
            "embedding": speaker.embed_windows, "clustering": cluster}[stage]
    kwargs = dict(identify_speakers=True, cancelled=lambda: stop.called)
    if mode == "standard":
        pipe = asr_pipeline.ASRPipeline(engine, vad, speaker_engine=speaker,
                                        speaker_service=enrollment, tagger=Mock())
        pipe._run_tagging = Mock()
        result = pipe.run(make_wav(), **kwargs)
        pipe._run_tagging.assert_not_called()
    else:
        result = vllm_offline.run_vllm_offline(
            engine, make_wav(), speaker_engine=speaker, speaker_service=enrollment, energy_vad=energy, **kwargs)
    assert stop.called
    enrollment.map_and_enroll_clusters.assert_not_called()
    if mode == "vllm":
        assert engine.transcribe.call_count == (1 if stage == "asr" else 0)
        assert speaker.embed_windows.called == (stage != "energy-vad")
        assert cluster.called == (stage in ("clustering", "asr"))
        assert result["full_text"] == ""
    else:
        assert engine.transcribe.call_count == (1 if stage == "asr" else 2)
        assert speaker.embed_windows.called == (stage in ("embedding", "clustering"))
        assert cluster.called == (stage == "clustering")
        assert result["full_text"] == ("你好。" if stage == "asr" else "你好。你好。")
