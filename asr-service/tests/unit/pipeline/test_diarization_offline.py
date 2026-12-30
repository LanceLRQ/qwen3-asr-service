"""离线说话人分离集成测试（fake speaker 引擎，不触真模型/音频）。

覆盖：_run_diarization 窗生成/抽稀、DiarizationResult 投票与衔接面、
run() 级别的启用/降级/关闭三态（容错对齐标点：失败不污染 segments）。
"""
import types

import numpy as np
import pytest
import soundfile as sf

from app.engines.asr_result import ASRResult, BackendCapabilities, WordTime
from app.engines.remote_asr_engine import RemoteASREngine
from app.pipeline.asr_pipeline import ASRPipeline
from app.runtime.speaker_cluster import DiarizationResult
from app.runtime.vllm_offline import run_vllm_offline

DIM = 192


def _unit(i: int) -> np.ndarray:
    v = np.zeros(DIM, dtype=np.float32)
    v[i] = 1.0
    return v


class FakeSpeakerEngine:
    """t<5s 的窗 → 说话人 0，之后 → 说话人 1。"""

    def __init__(self):
        self.calls: list[list] = []

    def embed_windows(self, wav, windows):
        self.calls.append(list(windows))
        return np.stack([_unit(0 if st < 5.0 else 1) for st, _ in windows])


class BoomSpeakerEngine:
    def embed_windows(self, wav, windows):
        raise RuntimeError("boom")


@pytest.fixture
def fake_wav_io(monkeypatch):
    """sf.read 返回 12s 假音频；sf.write 不落盘。"""
    monkeypatch.setattr(
        "app.pipeline.asr_pipeline.sf.read",
        lambda p, dtype=None: (np.zeros(16000 * 12, dtype=np.float32), 16000),
    )
    monkeypatch.setattr("app.pipeline.asr_pipeline.sf.write", lambda *a, **k: None)


def _make_pipe(speaker, vad_segments):
    asr = types.SimpleNamespace(
        capabilities=BackendCapabilities(),
        transcribe=lambda audio_path, language: ASRResult("你好"),
    )
    vad = types.SimpleNamespace(detect=lambda p: vad_segments)
    return ASRPipeline(asr_engine=asr, vad_engine=vad,
                       punc_engine=None, speaker_engine=speaker)


@pytest.mark.parametrize("mode", ["standard", "remote"])
@pytest.mark.parametrize("case", ["turn", "untimed", "missing", "one"])
def test_short_turns_in_one_recognition_chunk(make_wav, mode, case):
    # 400 ms 停顿不足以强制分句，两个 VAD 区间合并后仍要保留换人证据。
    vad = types.SimpleNamespace(detect=lambda _: [(0, 1900), (2300, 4800)])
    speaker = types.SimpleNamespace(embed_windows=lambda wav, windows: np.stack([
        _unit(0 if start < 1.9 or case == "one" else 1) for start, _ in windows]))
    words = [WordTime("你好", .3, 1.), WordTime("现在", 1.3, 1.8),
             WordTime("收到", 2.4, 2.9), WordTime("谢谢", 3.2, 4.6)]
    if case == "missing":
        words = words[:2]
    text = "".join(w.text for w in words)
    if mode == "standard":
        engine = types.SimpleNamespace(
            capabilities=BackendCapabilities(batch=True, word_timestamps=True),
            batch_transcribe=lambda **kw: [ASRResult(text, words=tuple(words) if kw["with_words"] else None)])
    else:
        engine = RemoteASREngine("http://upstream.invalid/v1", "asr", None, 5, word_timestamps=True)
        engine._request = lambda *a, **kw: {"text": text, "words": [
            {"word": w.text, "start": w.start, "end": w.end} for w in words]}
    result = ASRPipeline(engine, vad, speaker_engine=speaker).run(
        make_wav(5), options={"diarize": True, "with_words": case != "untimed"})
    assert result["full_text"] == text
    assert result["speakers"] == (["A"] if case == "one" else ["A", "B"])
    segments = result["segments"]
    if case == "turn":
        assert [(s["text"], s["speaker"], s["start"], s["end"]) for s in segments] == [
            ("你好现在", "A", .3, 1.8), ("收到谢谢", "B", 2.4, 4.6)]
    elif case == "untimed":
        assert len(segments) == 1 and "speaker" not in segments[0] and "words" not in segments[0]
    else:
        assert len(segments) == 1 and segments[0]["speaker"] == "A"
    if case != "untimed":
        assert [w for s in segments for w in s["words"]] == [vars(w) for w in words]
    assert result.get("warnings", []) == (["diarize"] if case in ("untimed", "missing") else [])


@pytest.mark.parametrize("mode", ["standard", "vllm"])
@pytest.mark.parametrize("case", ["turn", "same", "uncertain", "continuous", "untimed", "failed", "cancel",
                                  "limit", "minor", "multi"])
def test_final_sentence_inside_mixed_window(tmp_path, monkeypatch, mode, case):
    # 末句只有混合窗覆盖。延长首人发言形成大簇时，单个尾窗仍须经过小簇过滤。
    if case == "limit":
        monkeypatch.setattr("app.config.SPEAKER_MAX", 1)
    split = 5.25 if case == "minor" else 2.25
    path = str(tmp_path / "turn.wav")
    samples = np.repeat([.5, -.5], [round(split * 16000), 550 * 16])
    if case == "multi":
        samples[:24000] = .25
    sf.write(path, samples, 16000)
    gap = 0 if case == "continuous" else .15
    words = (WordTime("到", .1, .6), WordTime("结束", 1.6, split - gap), WordTime("好", split + gap, split + .45))
    engine = types.SimpleNamespace(
        capabilities=BackendCapabilities(word_timestamps=True),
        new_speech_detector=lambda: lambda samples: True,
        speech_spans=lambda wav, **kw: [(0, len(wav) // 16)],
        transcribe=lambda *a, **kw: ASRResult("到。结束。好！", words=words))
    vad = types.SimpleNamespace(detect=lambda path: [(0, len(samples) // 16)])
    cancelled = False

    def voice(clip):
        nonlocal cancelled
        if clip.max() == .25:
            return _unit(3)
        if clip.max() > 0:
            return _unit(0) if clip.min() > 0 else .8 * _unit(0) + .6 * _unit(2)
        if case == "failed":
            raise RuntimeError("声纹复核失败")
        cancelled = case == "cancel"
        if case == "uncertain" and len(clip) == 300 * 16:
            return _unit(2)
        return _unit(0 if case == "same" else 1)

    def embed(wav, windows):
        return np.stack([voice(wav[round(s * 16000):round(e * 16000)]) for s, e in windows])

    enrolled = []

    def identify(clusters, **kwargs):
        enrolled.extend(clusters)
        return [{"label": c["label"]} for c in clusters]

    speaker = types.SimpleNamespace(embed_windows=embed)
    service = types.SimpleNamespace(map_and_enroll_clusters=identify)
    options = dict(identify_speakers=True, options={"with_words": case != "untimed"}, cancelled=lambda: cancelled)
    if mode == "standard":
        pipe = ASRPipeline(engine, vad, speaker_engine=speaker, speaker_service=service)
        result = pipe.run(path, **options)
    else:
        result = run_vllm_offline(engine, path, speaker_engine=speaker, speaker_service=service, **options)
    assert result["full_text"] == "到。结束。好！"
    if case == "cancel":
        assert cancelled and not enrolled
        return
    if case == "turn":
        assert [s["speaker"] for s in result["segments"]] == ["A", "A", "B"]
        assert [c["dur_sec"] for c in enrolled] == pytest.approx([2.25, .55])
        assert np.array_equal(enrolled[1]["centroid"], _unit(1))
    elif case == "multi":
        assert [s["speaker"] for s in result["segments"]] == ["A", "B", "B"]
    else:
        assert {s["speaker"] for s in result["segments"]} == {"A"}
        assert [c["dur_sec"] for c in enrolled] == [split + .55]


# ─── DiarizationResult ───

def _result_two_speakers():
    windows = [(0.0, 1.5), (0.75, 2.25), (1.5, 3.0), (8.0, 9.5), (8.75, 10.25), (9.5, 11.0)]
    labels = np.array([0, 0, 0, 1, 1, 1])
    embs = np.stack([_unit(0)] * 3 + [_unit(1)] * 3)
    return DiarizationResult(windows, labels, embs)


def test_label_for_overlap_weighted_voting():
    diar = _result_two_speakers()
    assert diar.label_for(0.2, 2.8) == "A"
    assert diar.label_for(8.1, 10.9) == "B"


def test_label_for_cross_cluster_segment_majority():
    # 段横跨两簇：与 B 簇重叠更长 → 投给 B
    diar = _result_two_speakers()
    assert diar.label_for(2.0, 11.0) == "B"


def test_label_for_no_overlap_returns_none():
    diar = _result_two_speakers()
    assert diar.label_for(4.0, 7.0) is None


def test_labels_in_order_and_clusters():
    diar = _result_two_speakers()
    assert diar.labels_in_order == ["A", "B"]
    clusters = diar.clusters
    assert [c["label"] for c in clusters] == ["A", "B"]
    # dur_sec 为窗区间并集（滑窗重叠不重复计）：A=(0,3.0)，B=(8.0,11.0)
    assert clusters[0]["dur_sec"] == pytest.approx(3.0)
    assert clusters[1]["dur_sec"] == pytest.approx(3.0)
    for c in clusters:
        assert np.isclose(np.linalg.norm(c["centroid"]), 1.0, atol=1e-5)


def test_empty_result():
    diar = DiarizationResult([], [], [])
    assert diar.labels_in_order == []
    assert diar.clusters == []
    assert diar.label_for(0.0, 1.0) is None


# ─── _run_diarization ───

def test_run_diarization_windows_from_raw_vad(fake_wav_io):
    fake = FakeSpeakerEngine()
    pipe = _make_pipe(fake, [])
    diar = pipe._run_diarization("x.wav", [(0, 3000), (8000, 11000)])
    # 每段 3s → 各 3 窗；ms→s 换算正确
    assert fake.calls[0][0] == (0.0, 1.5)
    assert fake.calls[0][3] == (8.0, 9.5)
    assert len(fake.calls[0]) == 6
    assert diar.labels_in_order == ["A", "B"]


def test_diarization_tail_uses_real_audio_within_each_vad(fake_wav_io):
    fake = FakeSpeakerEngine()
    # 110 ms 偏移的整窗不能多切一次，末尾独立的短发言不能向前借音频。
    diar = _make_pipe(fake, [])._run_diarization("x.wav", [(110, 1610), (4300, 6100), (6400, 6900)])
    assert fake.calls[0] == [(.11, 1.61), (4.3, 5.8), (5.05, 6.1), (6.4, 6.9)]
    assert fake.calls[1] == [(4.6, 6.1)]
    assert diar.label_for(5.8, 6.1) == "A"
    assert diar.label_for(6.4, 6.9) == "B"


def test_diarization_rechecks_only_mixed_vad_even_if_last_two_windows_agree(fake_wav_io):
    fake = FakeSpeakerEngine()
    # 第一段 A A B B，第二段 B B。仅复核第一段的短尾窗。
    diar = _make_pipe(fake, [])._run_diarization("x.wav", [(3500, 6800), (7600, 9500)])
    assert fake.calls[1] == [(5.3, 6.8)]
    assert diar.labels_in_order == ["A", "B"]


def test_diarization_tail_context_does_not_extend_votes_or_enrollment(fake_wav_io):
    fake = FakeSpeakerEngine()
    diar = _make_pipe(fake, [])._run_diarization("x.wav", [(4800, 6700)])
    # 第二窗从 5.2 s 提取特征，但从原步长对应的 5.55 s 才参与投票和登记时长计算。
    assert fake.calls[1] == [(5.2, 6.7)]
    assert diar.label_for(5.2, 5.5, require_single=True) == "A"
    assert diar.label_for(6.4, 6.7) == "B"
    assert diar.clusters[1]["dur_sec"] == pytest.approx(1.15)


@pytest.mark.parametrize("left,right,mixed", [
    (0, 2, True),    # 两半分别属于相邻两人
    (1, 1, False),   # 中间确有第三人
    (0, 1, False),   # 只有一侧支持
    (2, 0, False),   # 两侧次序相反
])
def test_overlapping_turn_requires_both_halves(fake_wav_io, left, right, mixed):
    voices = {(0., 1.5): 0, (.75, 2.25): 1, (1.5, 3.): 2,
              (.75, 1.5): left, (1.5, 2.25): right}
    engine = types.SimpleNamespace(embed_windows=lambda wav, windows: np.stack(
        [_unit(voices[w]) for w in windows]))
    diar = _make_pipe(engine, [])._run_diarization("x.wav", [(0, 3000)])
    if mixed:
        assert diar.labels_in_order == ["A", "B"]
        assert diar.label_for(.75, 1.5, require_single=True) == "A"
        assert diar.label_for(1.5, 2.25, require_single=True) == "B"
        assert [c["dur_sec"] for c in diar.clusters] == [1.5, 1.5]
        assert np.array_equal(diar.clusters[1]["centroid"], _unit(2))
    else:
        assert diar.labels_in_order == ["A", "B", "C"]


def test_repeated_crossings_can_share_a_spurious_label(fake_wav_io):
    # A 到 B 和 B 到 A 的两扇混合窗可以聚在同一簇。
    voices = {(0., 1.5): 0, (.75, 2.25): 1, (1.5, 3.): 2, (2.25, 3.75): 1,
              (3., 4.5): 0, (.75, 1.5): 0, (1.5, 2.25): 2, (2.25, 3.): 2, (3., 3.75): 0}
    engine = types.SimpleNamespace(embed_windows=lambda wav, windows: np.stack(
        [_unit(voices[w]) for w in windows]))
    diar = _make_pipe(engine, [])._run_diarization("x.wav", [(0, 4500)])
    assert diar.labels_in_order == ["A", "B"]
    assert [diar.label_for(i, i + 1.5, require_single=True) for i in (0, 1.5, 3)] == ["A", "B", "A"]


def test_short_independent_voice_keeps_only_its_own_audio(fake_wav_io):
    # 另一 VAD 内的短发言需保留，但不能算上两半都有归属的混合窗。
    voices = {(0., 1.5): 0, (.75, 2.25): 1, (1.5, 3.): 2, (4., 4.25): 1,
              (.75, 1.5): 0, (1.5, 2.25): 2}
    engine = types.SimpleNamespace(embed_windows=lambda wav, windows: np.stack(
        [_unit(voices[w]) for w in windows]))
    diar = _make_pipe(engine, [])._run_diarization("x.wav", [(0, 3000), (4000, 4250)])
    assert diar.label_for(4., 4.25) == "C"
    assert diar.clusters[2]["dur_sec"] == pytest.approx(.25)


def test_adjacent_mixed_windows_do_not_leave_a_gap(fake_wav_io):
    voices = {(0., 1.5): _unit(0), (.75, 2.25): _unit(1), (1.5, 3.): _unit(2),
              (2.25, 3.75): _unit(3), (.75, 1.5): _unit(0), (2.25, 3.): _unit(3),
              (1.5, 2.25): (_unit(1) + _unit(2)) / np.sqrt(2)}
    engine = types.SimpleNamespace(embed_windows=lambda wav, windows: np.stack([voices[w] for w in windows]))
    diar = _make_pipe(engine, [])._run_diarization("x.wav", [(0, 3750)])
    assert diar.label_for(1.5, 2.25) is not None


def test_run_diarization_dilution(fake_wav_io, monkeypatch):
    monkeypatch.setattr("app.config.SPEAKER_MAX_WINDOWS", 4)
    fake = FakeSpeakerEngine()
    pipe = _make_pipe(fake, [])
    pipe._run_diarization("x.wav", [(0, 3000), (8000, 11000)])
    # 6 窗 > 上限 4 → 每 2 取 1 → 3 窗
    assert len(fake.calls[0]) == 3


def test_run_diarization_no_windows():
    pipe = _make_pipe(FakeSpeakerEngine(), [])
    diar = pipe._run_diarization("x.wav", [(1000, 1000)])  # 零长段 → 0 窗
    assert diar.labels_in_order == []


# ─── run() 三态 ───

@pytest.fixture
def run_env(monkeypatch, tmp_path, fake_wav_io):
    monkeypatch.setattr("app.pipeline.asr_pipeline.convert_to_wav", lambda a, b: None)
    monkeypatch.setattr("app.pipeline.asr_pipeline.get_audio_duration", lambda p: 12.0)


def test_run_speaker_enabled(run_env, tmp_path):
    pipe = _make_pipe(FakeSpeakerEngine(), [(0, 3000), (8000, 11000)])
    progress: list[float] = []
    result = pipe.run(str(tmp_path / "a.mp3"), progress_callback=progress.append)
    assert result["speakers"] == ["A", "B"]
    assert [seg["speaker"] for seg in result["segments"]] == ["A", "B"]
    assert 0.90 in progress and 0.95 in progress


def test_run_speaker_failure_degrades(run_env, tmp_path):
    pipe = _make_pipe(BoomSpeakerEngine(), [(0, 3000), (8000, 11000)])
    result = pipe.run(str(tmp_path / "a.mp3"))
    # 失败只丢标签：转写完整、无 speaker 字段、无 speakers 顶层键
    assert result["full_text"] == "你好你好"
    assert "speakers" not in result
    assert all("speaker" not in seg for seg in result["segments"])


def test_run_speaker_disabled_no_fields(run_env, tmp_path):
    pipe = _make_pipe(None, [(0, 3000), (8000, 11000)])
    result = pipe.run(str(tmp_path / "a.mp3"))
    assert "speakers" not in result
    assert all("speaker" not in seg for seg in result["segments"])


def test_run_no_vad_with_speaker_enabled(run_env, tmp_path):
    pipe = _make_pipe(FakeSpeakerEngine(), [])
    result = pipe.run(str(tmp_path / "a.mp3"))
    assert result["segments"] == []
    assert result["speakers"] == []
