"""用真实 v2 路由检查说话人识别和声音事件。只比较输出行为，不给模型打分。"""
from contextlib import contextmanager, ExitStack
import io
from itertools import groupby
import math
import time

import httpx
import numpy as np
import soundfile as sf

from checks import inspect_result

JOINED_TAIL_MS = {"cam-joined": 3000, "cam-tail-short": 750, "cam-tail-grid": 1000}


def _identity(result, identity):
    if result["matched"] is False:
        if any(result.get(key) is not None for key in ("speaker_id", "name", "score")):
            raise ValueError("拒识仍返回身份或分数")
        return "未命中"
    if result["matched"] is not True or (result["speaker_id"], result["name"]) != identity:
        raise ValueError("命中身份与匿名参照不一致")
    score = result["score"]
    if type(score) not in (int, float) or not 0 <= score <= 1:
        raise ValueError("识别分数异常")
    return "命中参照"


def _events(result, duration, with_scene):
    events = result["audio_events"]
    scenes = result.get("scene_timeline")
    if not isinstance(events, list):
        raise ValueError("事件应为数组")
    if not with_scene and scenes is not None:
        raise ValueError("关闭场景仍返回时间线")
    if with_scene and not isinstance(scenes, list):
        raise ValueError("场景时间线应为数组")
    for item in events + (scenes or []):
        start, end = item["start_ms"], item["end_ms"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= duration:
            raise ValueError("事件或场景时间越界")
        if not isinstance(item["label"], str) or not item["label"].strip():
            raise ValueError("事件或场景标签异常")
    for event in events:
        score = event["confidence"]
        if type(score) not in (int, float) or not 0 <= score <= 1:
            raise ValueError("事件置信度异常")
    if with_scene:
        end = 0
        for scene in scenes:
            if scene["start_ms"] != end:
                raise ValueError("场景时间线存在断点或重叠")
            if not all(math.isfinite(v) for v in scene["scene_scores"].values()):
                raise ValueError("场景分数异常")
            end = scene["end_ms"]
        if end != duration:
            raise ValueError("场景未覆盖整段音频")
    labels = "、".join(dict.fromkeys(e["label"] for e in events)) or "无事件"
    timeline = " → ".join(s["label"] for s in scenes) if with_scene else "已关闭"
    return f"{labels}，场景 {timeline}"


def _request(client, key, path, *, identity=None, with_scene=True):
    kind = "speaker" if identity else "event"
    row = dict(id=key, kind=kind, issues=[], result={}, summary="")
    start = time.perf_counter()
    try:
        files = {"file": (path.name, path.read_bytes(), "audio/wav")}
        if identity:
            response = client.post("/v2/speakers/identify", files=files)
        else:
            response = client.post("/v2/audio/tag", files=files, data={"with_scene": str(with_scene).lower()})
        result = response.raise_for_status().json()
        if identity:
            relation = "同人" if key.endswith("-same") else "异人"
            row["summary"] = relation + "，" + _identity(result, identity)
        else:
            row["summary"] = _events(result, round(sf.info(path).duration * 1000), with_scene)
            if key == "silence" and (result["audio_events"] or any(
                    s["label"] != "silence" for s in result["scene_timeline"])):
                row["issues"].append("全零输入出现事件或非静音场景")
        row["result"] = result
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        row["issues"].append(f"{type(exc).__name__} {exc}")
    row["client_s"] = round(time.perf_counter() - start, 5)
    return row


def joined_case(http, paths, key="cam-joined"):
    """复用 CAM++ 原声，紧接第二人的录音开头，服务端不接收拼接位置。"""
    row = dict(id=key, kind="diarization", issues=[], result={}, summary="")
    a, rate = sf.read(paths["1_a"], dtype="int16")
    b, _ = sf.read(paths["2_a"], dtype="int16", frames=rate * JOINED_TAIL_MS[key] // 1000)
    audio = io.BytesIO()
    sf.write(audio, np.concatenate([a, b]), rate, format="WAV", subtype="PCM_16")
    start = time.perf_counter()
    try:
        response = http.post("/v2/asr/sync", files={"file": ("joined.wav", audio.getvalue(), "audio/wav")},
                             data=dict(language="zh", with_words=True, diarize=True, max_segment=5))
        result = response.raise_for_status().json()
        turns = [label for label, _ in groupby(s.get("speaker") or "?" for s in result["segments"])]
        speakers = result.get("speakers", [])
        row["result"] = result
        row["summary"] = f'无间隔拼接，返回 {len(speakers)} 人，正文 {" → ".join(turns)}'
        if len(speakers) != 2 or len(set(turns)) != 2 or turns != speakers or "diarize" in result.get("warnings", []):
            row["issues"].append("双人拼接的标签列表与两轮正文不一致")
        if key != "cam-joined":
            sample = dict(source="cam", id=key, seconds=(len(a) + len(b)) / rate)
            row["issues"].extend(inspect_result(sample, result, words=True, diarize=True))
            if "with_words" in result.get("warnings", []):
                row["issues"].append("短发言的词时间降级")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        row["issues"].append(f"{type(exc).__name__} {exc}")
    row["client_s"] = round(time.perf_counter() - start, 5)
    return row


def speaker_cases(client, service, paths):
    for group, ref, same, other, identity in [
        ("cam", "1_b", "1_a", "2_a", ("a" * 32, "A")),
        ("aishell", "066", "014", "016", ("b" * 32, "B")),
    ]:
        if ref not in paths:
            continue
        # 只为识别读侧构造单行匿名参照，不调用登记，也不把声纹写入数据库。
        vector, _, _ = service._embed_file(str(paths[ref]), purpose="对照")
        service.store._cache = (vector[None, :], [identity[0]], [identity[1]])
        yield _request(client, f"{group}-same", paths[same], identity=identity)
        yield _request(client, f"{group}-other", paths[other], identity=identity)


def event_cases(client, paths):
    for key in ("dog", "rain", "sneeze", "helicopter", "short", "silence", "cry", "chainsaw"):
        if key in paths:
            row = _request(client, key, paths[key])
            if key == "rain":
                rain = row["result"].get("audio_events")
            yield row
    control = _request(client, "rain-no-scene", paths["rain"], with_scene=False)
    if rain is not None and not control["issues"] and rain != control["result"]["audio_events"]:
        control["issues"].append("关闭场景后事件发生变化")
    yield control


@contextmanager
def _client(kind, context):
    import torch
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import config as cfg

    torch.set_num_threads(2)
    app = FastAPI()
    service = None
    with ExitStack() as stack:
        if kind == "speaker":
            from app.api import speaker_routes
            from app.engines.speaker_embedding_engine import SpeakerEmbeddingEngine
            from app.engines.vad_engine import VADEngine
            from app.runtime.speaker_service import SpeakerService
            from app.runtime.speaker_store import SpeakerStore

            vad, engine = VADEngine(), SpeakerEmbeddingEngine()
            vad.load()
            engine.load()
            store = SpeakerStore(":memory:", engine.MODEL_TAG)
            stack.callback(store.close)
            service = SpeakerService(store, engine, vad)
            speaker_routes.init_speaker_routes(service)
            stack.callback(speaker_routes.init_speaker_routes, None)
            app.include_router(speaker_routes.build_speakers_router())
            context[kind] = dict(engine=engine.MODEL_TAG, vad=vad.source, threshold=cfg.SPEAKER_ID_THRESHOLD,
                                 margin=cfg.SPEAKER_ID_MARGIN, min_sec=cfg.SPEAKER_ENROLL_MIN_SEC)
        else:
            from app.api import routes
            from app.engines.panns_tagger_engine import PANNsTaggerEngine

            tagger = PANNsTaggerEngine(variant="16k", device="cuda")
            tagger.load()
            routes.init_routes(None, tagger=tagger)
            stack.callback(routes.init_routes, None)
            app.include_router(routes.build_offline_router("/v2"))
            context[kind] = dict(engine=tagger.BACKEND, variant=tagger.variant, device="cuda",
                                 interval_ms=cfg.AUDIO_TAGGING_INTERVAL_MS, topk=cfg.AUDIO_TAGGING_TOPK,
                                 scene_preset=cfg.SCENE_PRESET, silence_dbfs=cfg.SCENE_SILENCE_DBFS)
        headers = {"Authorization": f"Bearer {cfg.API_KEY}"} if cfg.API_KEY else {}
        with TestClient(app, headers=headers, raise_server_exceptions=False) as client:
            yield client, service


def evaluate(http, caps, paths, *, local):
    context, cases, skipped = dict(local=local), [], []
    if caps.get("speaker_labels") and caps.get("word_timestamps"):
        cases.extend(joined_case(http, paths, key) for key in JOINED_TAIL_MS)
    else:
        skipped.append("无间隔双人拼接需要分人和词时间")
    if local:
        for kind in ("speaker", "event"):
            try:
                with _client(kind, context) as (client, service):
                    if kind == "speaker":
                        cases.extend(speaker_cases(client, service, paths))
                    else:
                        cases.extend(event_cases(client, paths))
            except Exception as exc:
                cases.append(dict(id=f"{kind}-init", kind=kind, issues=[f"{type(exc).__name__} {exc}"],
                                  summary="专项准备失败", result={}, client_s=0))
    else:
        skipped.append("已有服务不加载匿名参照，跳过同异人识别")
        if caps.get("audio_tagging"):
            defaults = caps.get("defaults", {})
            context["event"] = dict(engine=defaults.get("audio_tagging_engine"),
                                    variant=defaults.get("audio_tagging_panns_variant"),
                                    scene_preset=caps.get("scene_preset"))
            cases.extend(event_cases(http, paths))
        else:
            skipped.append("服务未开启声音事件识别")
    return dict(context=context, cases=cases, skipped=skipped)
