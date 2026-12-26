"""三种离线模式 × 四种输入 × 四个入口。每组用同一份完整业务结果作对照。"""
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
import soundfile as sf
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config as cfg
from app.api import routes
from app.engines.asr_result import ASRResult, BackendCapabilities, WordTime
from app.engines.remote_asr_engine import RemoteASREngine
from app.offline import OfflineASR
from app.pipeline.asr_pipeline import ASRPipeline
from app.runtime.vllm_offline import run_vllm_offline


def _recognize(samples, language, with_words):
    # 每秒一种电平，正、负分别代表两个不同的词，零代表静音。
    assert language == "Chinese"
    if not samples[0]:
        return ASRResult("")
    token = "早安" if samples[0] > 0 else "再见"
    words = (WordTime(token, 0.1, 0.8),) if with_words else None
    return ASRResult(token + "。", language, words)


def _upstream(method, path, *, data, files):
    assert (method, path) == ("POST", "/audio/transcriptions")
    assert data == {"model": "asr", "language": "zh"}
    samples, _ = sf.read(files["file"][1])
    return {"text": _recognize(samples, "Chinese", False).text}


@pytest.fixture(scope="module", params=["standard", "remote", "vllm"])
def backend(request, tmp_path_factory):
    mode = request.param
    root = tmp_path_factory.mktemp(mode)
    work, uploads = root / "work", root / "uploads"
    work.mkdir()
    engine = SimpleNamespace(capabilities=BackendCapabilities(
        batch=mode == "standard", word_timestamps=True))
    if mode == "vllm":
        engine.split_chunks = lambda wav, sr, sec: [(wav[:sr], 0.0), (wav[2 * sr:], 2.0)]
        engine.transcribe = lambda audio, language, with_words, chunk_id: _recognize(
            audio[0], language, with_words)
        run = partial(run_vllm_offline, engine, work_dir=work)
    else:
        def detect(path):
            samples, sr = sf.read(path)
            return [(i * 1000, (i + 1) * 1000) for i, level in enumerate(samples[::sr]) if level]

        aligner = None
        if mode == "remote":
            engine = RemoteASREngine("http://upstream.invalid/v1", "asr", None, 5)
            engine._request = _upstream
            aligner = SimpleNamespace(align=lambda path, text, language: [
                {"text": text.rstrip("。"), "start": 0.1, "end": 0.8}])
        else:
            engine.batch_transcribe = lambda audio_paths, language, with_words: [
                _recognize(sf.read(path)[0], language, with_words) for path in audio_paths]
        run = ASRPipeline(engine, SimpleNamespace(detect=detect), aligner=aligner, work_dir=work).run

    with patch.multiple(cfg, API_KEY=None, MAX_SEGMENT_DURATION=1, VLLM_OFFLINE_CHUNK_SEC=1), \
            patch.multiple(routes, UPLOADS_DIR=str(uploads), _task_manager=None, _task_store=None,
                           _tagger=None, _scene_map=None, _runner=None), \
            OfflineASR(run, {"mode": mode, "word_timestamps": True}) as service:
        routes.init_routes(service.tasks, runner=service.runner)
        app = FastAPI()
        app.include_router(routes.build_offline_router("/v2"))
        with TestClient(app) as client:
            yield mode, service, client, work, uploads


@pytest.mark.parametrize("entry", ["python", "python-task", "http", "http-task"])
@pytest.mark.parametrize("case", ["short", "multi", "silence", "unavailable"])
def test_offline_entries(backend, entry, case, tmp_path):
    mode, service, client, work, uploads = backend
    source = tmp_path / "audio.wav"
    levels = {"short": [0.25], "multi": [0.25, 0, -0.25], "silence": [0], "unavailable": [-0.25]}
    sf.write(source, np.repeat(levels[case], 16000).astype("float32"), 16000)
    original = source.read_bytes()
    options = {"language": "zh-CN", "with_words": case != "short", "diarize": case == "unavailable"}
    before = {task["task_id"] for task in service.tasks.list_tasks()}
    if entry == "python":
        result = service.transcribe(str(source), **options)
    elif entry == "python-task":
        task_id = service.submit(str(source), **options)
    else:
        url = "/v2/asr/sync" if entry == "http" else "/v2/asr"
        response = client.post(url, files={"file": ("audio.wav", original, "audio/wav")}, data=options)
        assert response.status_code == 200, response.text
        if entry == "http":
            result = response.json()
        else:
            task_id = response.json()["task_id"]
    if entry.endswith("-task"):
        assert task_id not in before
        before.add(task_id)
        task = service.tasks.wait_done(task_id, timeout=5)
        assert task["status"] == "completed", task
        if entry == "http-task":
            task = client.get(f"/v2/tasks/{task_id}").json()
            assert task["status"] == "completed"
        result = task["result"]
    assert {task["task_id"] for task in service.tasks.list_tasks()} == before
    assert source.read_bytes() == original
    assert not list(uploads.glob("*")) and not list(work.iterdir())

    segments = []
    if case == "short":
        segments = [{"text": "早安。", "start": 0.0, "end": 1.0}]
    elif case in ("multi", "unavailable"):
        tokens = ["早安", "再见"] if case == "multi" else ["再见"]
        for i, token in enumerate(tokens):
            word = {"text": token, "start": 2 * i + 0.1, "end": 2 * i + 0.8}
            segments.append({**word, "text": token + "。", "words": [word]})
    expected = {"full_text": "".join(s["text"] for s in segments), "segments": segments,
                "language": "Chinese", "align_enabled": True, "punc_enabled": mode == "vllm"}
    if case == "unavailable":
        expected["warnings"] = ["diarize"]
    assert result == expected
