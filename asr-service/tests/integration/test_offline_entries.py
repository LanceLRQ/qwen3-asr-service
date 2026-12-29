"""三种离线模式 × 四种输入 × 四个入口。每组用同一份完整业务结果作对照。"""
from contextlib import nullcontext
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock, patch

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
    if data == {"model": "asr"}:
        return {"text": "早安。"}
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
        engine.new_speech_detector = lambda: lambda pcm: np.max(np.abs(pcm)) > 0.1
        engine.split_chunks = lambda wav, sr, sec: [(wav[:sr], 0.0), (wav[2 * sr:], 2.0)]
        engine.transcribe = lambda audio, language, with_words, chunk_id: _recognize(
            audio[0], language, with_words)
        run = partial(run_vllm_offline, engine, work_dir=work)
    else:
        def detect(path):
            samples, sr = sf.read(path)
            return [(i * 1000, (i + 1) * 1000) for i, level in enumerate(samples[::sr]) if abs(level) > 0.1]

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
@pytest.mark.parametrize("case", ["short", "multi", "silence", "noise", "unavailable"])
def test_offline_entries(backend, entry, case, tmp_path):
    mode, service, client, work, uploads = backend
    source = tmp_path / "audio.wav"
    levels = {"short": [0.25], "multi": [0.25, 0, -0.25], "silence": [0], "unavailable": [-0.25]}
    if case == "noise":
        samples = np.random.default_rng(103).uniform(-0.05, 0.05, 16000)
    else:
        samples = np.repeat(levels[case], 16000).astype("float32")
    sf.write(source, samples, 16000)
    options = {"language": "zh-CN", "with_words": case != "short", "diarize": case == "unavailable"}
    result = _submit(entry, service, client, source, options, work, uploads)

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


@pytest.mark.parametrize("backend", ["remote"], indirect=True)
@pytest.mark.parametrize("entry", ["python", "python-task", "http", "http-task"])
def test_ignored_remote_hint_across_entries(backend, entry, tmp_path):
    _, service, client, work, uploads = backend
    source = tmp_path / "audio.wav"
    sf.write(source, np.full(16000, 0.25), 16000)
    result = _submit(entry, service, client, source, {"language": "yue", "with_words": False}, work, uploads)
    assert result["full_text"] == "早安。"
    assert result["language"] is None
    assert result["warnings"] == ["language"]


def _submit(entry, service, client, source, options, work, uploads):
    original = source.read_bytes()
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
    return result


@pytest.mark.parametrize("entry", ["python", "python-task", "http", "http-task"])
@pytest.mark.parametrize("case", [
    "with_words", "with_punc", "diarize", "all", "success", "silence", "disabled", "unavailable",
])
def test_auxiliary_failures_per_entry(entry, case, tmp_path, make_wav, monkeypatch):
    from shutil import copyfile

    monkeypatch.setattr("app.pipeline.asr_pipeline.convert_to_wav", copyfile)
    work, uploads = tmp_path / "work", tmp_path / "uploads"
    work.mkdir()
    source = tmp_path / "audio.wav"
    make_wav(4)
    engine = SimpleNamespace(capabilities=BackendCapabilities(),
                             transcribe=Mock(return_value=ASRResult("测试", "Chinese")))
    vad = SimpleNamespace(detect=Mock(return_value=[] if case == "silence" else [(0, 1200), (2500, 3900)]))
    punc = SimpleNamespace(restore=Mock(return_value="测试。"))
    aligner = SimpleNamespace(align=Mock(return_value=[{"text": "测试", "start": 0.1, "end": 0.9}]))
    speaker = SimpleNamespace(embed_windows=Mock(side_effect=lambda wav, windows:
                                                 np.tile([1., 0.], (len(windows), 1))))
    steps = {"with_punc": punc.restore, "with_words": aligner.align, "diarize": speaker.embed_windows}
    failed = [name for name in steps if case in (name, "all", "unavailable")]
    for name in failed:
        steps[name].side_effect = RuntimeError("private-token")
    args = {} if case == "unavailable" else dict(punc_engine=punc, aligner=aligner, speaker_engine=speaker)
    pipe = ASRPipeline(engine, vad, **args, work_dir=work)
    options = {key: case != "disabled" for key in steps}
    with patch.multiple(cfg, API_KEY=None, MAX_SEGMENT_DURATION=2), \
            patch.multiple(routes, UPLOADS_DIR=str(uploads), _task_manager=None, _task_store=None,
                           _tagger=None, _scene_map=None, _runner=None), \
            OfflineASR(pipe.run, {"mode": "standard"}) as service:
        routes.init_routes(service.tasks, runner=service.runner)
        app = FastAPI()
        app.include_router(routes.build_offline_router("/v2"))
        with TestClient(app) as client:
            result = _submit(entry, service, client, source, options, work, uploads)
    vad.detect.assert_called_once()
    assert "private-token" not in str(result)
    assert sorted(result.get("warnings", [])) == sorted(failed)
    assert engine.transcribe.call_count == (0 if case == "silence" else 2)
    active = case not in ("disabled", "silence", "unavailable")
    assert [fn.call_count for fn in steps.values()] == ([2, 2, 1] if active else [0, 0, 0])
    if case == "silence":
        assert result["segments"] == [] and not result["full_text"]
        return
    assert result["full_text"] == ("测试。" if active and "with_punc" not in failed else "测试") * 2
    for seg in result["segments"]:
        assert ("words" in seg) is (active and "with_words" not in failed)
        assert ("speaker" in seg) is (active and "diarize" not in failed)


@pytest.mark.parametrize("entry", ["python", "python-task", "http", "http-task", "openai", "gateway"])
def test_all_chunks_failed_is_not_silence(entry, make_client, make_wav, tmp_path, monkeypatch):
    from pathlib import Path

    from app.api.compat import openai_routes
    from app.api.compat.errors import register_compat_exception_handlers
    from app.engines.asr_result import TranscriptionError

    monkeypatch.setattr(cfg, "API_KEY", None)
    monkeypatch.setattr(cfg, "MAX_SEGMENT_DURATION", 1)
    source = Path(make_wav(3))
    files = {"file": ("audio.wav", source.read_bytes(), "audio/wav")}
    failure = RuntimeError("private-model-error")
    engine = SimpleNamespace(capabilities=BackendCapabilities(batch=True),
                             batch_transcribe=Mock(side_effect=failure), transcribe=Mock(side_effect=failure))
    vad = SimpleNamespace(detect=lambda _: [(0, 1000), (2000, 3000)])
    with OfflineASR(ASRPipeline(engine, vad).run, {}) as service:
        client = make_client(task_manager=service.tasks)
        routes.init_routes(service.tasks, runner=service.runner)
        if entry == "python":
            with pytest.raises(TranscriptionError) as exc:
                service.transcribe(source)
            assert "private-model-error" not in str(exc.value)
        elif entry.endswith("-task"):
            task_id = (service.submit(source) if entry == "python-task" else
                       client.post("/v2/asr", files=files).json()["task_id"])
            task = service.tasks.wait_done(task_id, timeout=5)
            assert task["status"] == "failed" and "private-model-error" not in task["error"]
        elif entry == "http":
            response = client.post("/v2/asr/sync", files=files)
            assert response.status_code == 500 and "private-model-error" not in response.text
        else:
            monkeypatch.setattr(openai_routes, "UPLOADS_DIR", routes.UPLOADS_DIR)
            monkeypatch.setattr(openai_routes, "_task_manager", service.tasks)
            register_compat_exception_handlers(client.app)
            client.app.include_router(openai_routes.build_openai_router())
            url = "/compat/openai/v1"
            if entry == "openai":
                response = client.post(url + "/audio/transcriptions", data={"model": "asr"}, files=files)
                assert response.status_code == 500 and "private-model-error" not in response.text
                assert response.json()["error"]["type"] == "server_error"
            else:
                # HTTP 传输接到本项目的 OpenAI 入口，网关实际解析其状态码和响应。
                remote = RemoteASREngine("http://testserver" + url, "asr", None, 5)
                with OfflineASR(ASRPipeline(remote, vad).run, {}) as gateway:
                    routes.init_routes(gateway.tasks, runner=gateway.runner)
                    with patch("httpx.Client", return_value=client):
                        response = client.post("/v2/asr/sync", files=files)
                    assert response.status_code == 502
    assert source.exists() and not list((tmp_path / "uploads").glob("*"))


@pytest.mark.parametrize("batch", [False, True])
def test_partial_failure_preserves_transcript_and_warns_once(batch, make_wav, monkeypatch):
    monkeypatch.setattr(cfg, "MAX_SEGMENT_DURATION", 1)
    failure = RuntimeError("failed")
    engine = SimpleNamespace(capabilities=BackendCapabilities(batch=batch),
                             batch_size=1, batch_transcribe=Mock(side_effect=[[ASRResult("好。")], failure]),
                             transcribe=Mock(side_effect=[failure, failure] if batch else
                                             [ASRResult("好。"), failure, failure]))
    vad = SimpleNamespace(detect=lambda _: [(0, 1000), (1500, 3500), (4000, 5000)])
    result = ASRPipeline(engine, vad).run(make_wav(5), options={"max_segment": 1})
    assert result["full_text"] == "好。"
    assert [s["text"] for s in result["segments"]] == ["好。", "[识别失败]", "[识别失败]"]
    assert result["segments"][1] == {"start": 1.5, "end": 3.5, "text": "[识别失败]"}
    assert result.get("warnings") == ["asr"]


@pytest.mark.parametrize("limit", [5, 30])
@pytest.mark.parametrize("with_words", [False, True])
def test_gateway_rejects_incomplete_openai_transcription(
        make_client, make_wav, monkeypatch, limit, with_words):
    from pathlib import Path

    from app.api.compat import openai_routes
    from app.api.compat.errors import register_compat_exception_handlers

    # 网关限 5 秒时第二次上传全部失败，限 30 秒时一次上传在上游被切成两块，只有后一块失败。
    def detect(path):
        ms = round(sf.info(path).duration * 1000)
        return [(0, 2000), (3000, 6000)] if ms == 6000 else [(0, ms)]

    monkeypatch.setattr(cfg, "API_KEY", None)
    monkeypatch.setattr(cfg, "MAX_SEGMENT_DURATION", 5)
    vad = SimpleNamespace(detect=detect)
    ok = ASRResult("收到。", "Chinese", (WordTime("收到", .25, 1.1),))
    engine = SimpleNamespace(capabilities=BackendCapabilities(word_timestamps=True),
                             transcribe=Mock(side_effect=[ok, RuntimeError("private-error")] * 2))
    url = "http://testserver/compat/openai/v1"
    remote = RemoteASREngine(url, "asr", None, 5, word_timestamps=with_words)
    files = {"file": ("audio.wav", Path(make_wav(6)).read_bytes(), "audio/wav")}
    data = {"max_segment": limit, "with_words": with_words}
    with OfflineASR(ASRPipeline(engine, vad).run, {}) as upstream, \
            OfflineASR(ASRPipeline(remote, vad).run, {}) as gateway:
        client = make_client(task_manager=gateway.tasks)
        routes.init_routes(gateway.tasks, runner=gateway.runner)
        monkeypatch.setattr(openai_routes, "UPLOADS_DIR", routes.UPLOADS_DIR)
        monkeypatch.setattr(openai_routes, "_task_manager", upstream.tasks)
        register_compat_exception_handlers(client.app)
        client.app.include_router(openai_routes.build_openai_router())
        with patch("httpx.Client", return_value=nullcontext(client)):
            response = client.post("/v2/asr/sync", files=files, data=data)
            task_id = client.post("/v2/asr", files=files, data=data).json()["task_id"]
            task = gateway.tasks.wait_done(task_id, timeout=5)
        assert response.status_code == 502 and "private-error" not in response.text
        assert task["status"] == "failed" and "HTTP 500" in task["error"]
        assert engine.transcribe.call_count == 4
