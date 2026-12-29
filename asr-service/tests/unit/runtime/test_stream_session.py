"""app/runtime/stream_session.py 测试（mock svad/asr/punc，真实 executor + Semaphore）。

异步用例依赖 pytest-asyncio（asyncio_mode=auto）。验证按句 final 产出、seg_id 递增、
时间戳偏移、对齐 words、标点、长句兜底、flush 末句，以及 backend 并发准入与 AudioBuffer。
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import numpy as np
import pytest

from app.engines.asr_result import ASRResult, BackendCapabilities, WordTime
from app.engines.vad_engine import VADEngine
from app.runtime.speaker_service import SpeakerService
from app.runtime.speaker_store import SpeakerStore
from app.runtime.stream_session import StreamSession, VadOfflineBackend, AudioBuffer


class FakeSVAD:
    """按 feed 调用序号返回脚本化事件；is_final 调用返回 final_events。"""

    def __init__(self, events_by_call=None, final_events=None):
        self.events_by_call = events_by_call or {}
        self.final_events = final_events or []
        self.calls = 0

    source = "test"

    def create_session(self, **kwargs):
        return self

    def close(self):
        pass

    def flush(self):
        return list(self.final_events)

    def feed(self, arr):
        ev = self.events_by_call.get(self.calls, [])
        self.calls += 1
        return list(ev)


def _pcm_ms(ms, sr=16000):
    """生成 ms 毫秒的非零 PCM16 字节（int16）。"""
    n = int(ms * sr / 1000)
    return (np.ones(n, dtype="<i2") * 1000).tobytes()


def _make_session(svad, *, enable_words=False, punc=None, max_segment_sec=30,
                  asr_result=None, speaker=None, speaker_service=None,
                  identify=False):
    asr = MagicMock()
    asr.transcribe_array.return_value = asr_result or ASRResult("hi")
    executor = ThreadPoolExecutor(max_workers=2)
    sem = asyncio.Semaphore(1)
    s = StreamSession("sid", svad, asr, punc, executor, sem,
                      enable_words=enable_words, max_segment_sec=max_segment_sec,
                      speaker=speaker, speaker_service=speaker_service)
    s.configure({"audio_fs": 16000, "identify_speakers": identify})
    return s, asr, executor


async def _collect(agen):
    return [m async for m in agen]


# ─── StreamSession ───

async def test_complete_event_emits_final():
    svad = FakeSVAD(events_by_call={0: [{"type": "complete", "start": 0, "end": 1000}]})
    s, asr, ex = _make_session(svad)
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(1000)))
        assert len(msgs) == 1
        m = msgs[0]
        assert m["type"] == "final" and m["seg_id"] == 0
        assert m["text"] == "hi"
        assert m["start"] == 0 and m["end"] == 1000
        assert "words" not in m
    finally:
        ex.shutdown(wait=False)


async def test_start_then_end_emits_final():
    svad = FakeSVAD(events_by_call={
        0: [{"type": "start", "start": 0, "end": None}],
        1: [{"type": "end", "start": None, "end": 1000}],
    })
    s, asr, ex = _make_session(svad)
    try:
        assert await _collect(s.feed_audio(_pcm_ms(500))) == []     # 仅 start，无输出
        msgs = await _collect(s.feed_audio(_pcm_ms(500)))           # end → final
        assert len(msgs) == 1
        assert msgs[0]["start"] == 0 and msgs[0]["end"] == 1000
    finally:
        ex.shutdown(wait=False)


async def test_seg_id_increments_across_finals():
    svad = FakeSVAD(events_by_call={
        0: [{"type": "complete", "start": 0, "end": 500}],
        1: [{"type": "complete", "start": 500, "end": 1000}],
    })
    s, asr, ex = _make_session(svad)
    try:
        m0 = await _collect(s.feed_audio(_pcm_ms(500)))
        m1 = await _collect(s.feed_audio(_pcm_ms(500)))
        assert m0[0]["seg_id"] == 0
        assert m1[0]["seg_id"] == 1
    finally:
        ex.shutdown(wait=False)


async def test_flush_emits_pending_segment():
    # 收到 start 未收到 end，flush 时冲刷剩余缓冲
    svad = FakeSVAD(events_by_call={0: [{"type": "start", "start": 0, "end": None}]})
    s, asr, ex = _make_session(svad)
    try:
        await _collect(s.feed_audio(_pcm_ms(800)))
        flushed = await _collect(s.flush())
        assert len(flushed) == 1
        assert flushed[0]["type"] == "final"
        assert flushed[0]["start"] == 0
    finally:
        ex.shutdown(wait=False)


async def test_words_attached_when_enabled():
    word = WordTime("a", 0.1, 0.5)
    item = ASRResult("a", words=(word,))
    svad = FakeSVAD(events_by_call={0: [{"type": "complete", "start": 1000, "end": 2000}]})
    s, asr, ex = _make_session(svad, enable_words=True, asr_result=item)
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(2000)))
        assert "words" in msgs[0]
        # 偏移叠加：start_ms=1000 -> +1.0s
        assert msgs[0]["words"][0] == {"text": "a", "start": 1.1, "end": 1.5}
    finally:
        ex.shutdown(wait=False)


async def test_punctuation_applied():
    punc = MagicMock()
    punc.restore.return_value = "hi。"
    svad = FakeSVAD(events_by_call={0: [{"type": "complete", "start": 0, "end": 1000}]})
    s, asr, ex = _make_session(svad, punc=punc)
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(1000)))
        assert msgs[0]["text"] == "hi。"
        punc.restore.assert_called_once()
    finally:
        ex.shutdown(wait=False)


async def test_long_segment_fallback_split():
    # start 后长时间无 end，超过 max_segment_sec 强制切分
    svad = FakeSVAD(events_by_call={0: [{"type": "start", "start": 0, "end": None}]})
    s, asr, ex = _make_session(svad, max_segment_sec=1)  # 1s 阈值
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(1500)))  # 1.5s > 1s
        assert len(msgs) == 1
        assert msgs[0]["type"] == "final"
        assert msgs[0]["start"] == 0
    finally:
        ex.shutdown(wait=False)


# ─── VadOfflineBackend ───

async def test_backend_acquire_limit_and_release():
    vad = VADEngine()
    vad._model = MagicMock()
    asr = MagicMock()
    asr.capabilities = BackendCapabilities(word_timestamps=False)
    backend = VadOfflineBackend(asr, vad, None, max_sessions=2, asr_concurrency=1)
    try:
        assert await backend.acquire() is True
        assert await backend.acquire() is True
        assert await backend.acquire() is False      # 超额
        backend.release(backend.create_session("x"))  # 释放一个
        assert await backend.acquire() is True
    finally:
        backend.shutdown()


async def test_shutdown_waits_for_disconnected_decode():
    from threading import Event

    started, finish = Event(), Event()

    def decode(*args):
        started.set()
        assert finish.wait(5)
        return ASRResult("done")

    asr = MagicMock(capabilities=BackendCapabilities())
    asr.transcribe_array.side_effect = decode
    backend = VadOfflineBackend(asr, FakeSVAD({0: [{"type": "complete", "start": 0, "end": 500}]}))
    session = backend.create_session("sid")
    consumer = asyncio.create_task(_collect(session.feed_audio(_pcm_ms(500))))
    assert await asyncio.to_thread(started.wait, 2)
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await consumer
    backend.release(session)
    shutdown = asyncio.create_task(asyncio.to_thread(backend.shutdown))
    try:
        done, _ = await asyncio.wait([shutdown], timeout=0.1)
        assert not done
    finally:
        finish.set()
        await asyncio.wait_for(shutdown, timeout=2)


def test_backend_capabilities_reflect_align():
    vad = VADEngine()
    vad._model = MagicMock()
    asr_aligned = MagicMock()
    asr_aligned.capabilities = BackendCapabilities(word_timestamps=True)
    b1 = VadOfflineBackend(asr_aligned, vad, None)
    assert b1.capabilities["word_timestamps"] is True
    b1.shutdown()

    asr_plain = MagicMock()
    asr_plain.capabilities = BackendCapabilities(word_timestamps=False)
    b2 = VadOfflineBackend(asr_plain, vad, None)
    assert b2.capabilities["word_timestamps"] is False
    b2.shutdown()


# ─── 输入校验（audio_fs）───

@pytest.mark.parametrize("bad_fs", [0, -1, 1, 7999, 96001, "abc", {}])
def test_configure_rejects_invalid_audio_fs(bad_fs):
    s = StreamSession("sid", FakeSVAD(), MagicMock(), None,
                      ThreadPoolExecutor(max_workers=1), asyncio.Semaphore(1))
    with pytest.raises(ValueError):
        s.configure({"audio_fs": bad_fs})


@pytest.mark.parametrize("ok_fs", [8000, 16000, 48000, 96000])
def test_configure_accepts_valid_audio_fs(ok_fs):
    s = StreamSession("sid", FakeSVAD(), MagicMock(), None,
                      ThreadPoolExecutor(max_workers=1), asyncio.Semaphore(1))
    s.configure({"audio_fs": ok_fs})
    assert s.audio_fs == ok_fs


@pytest.mark.parametrize("raw,expected", [
    ("zh", "Chinese"),        # ISO 码
    ("Zh", "Chinese"),        # 大小写不敏感
    ("zh-CN", "Chinese"),     # 带地区子标签
    ("Chinese", "Chinese"),   # 已是规范名
    ("xx", None),             # 未识别 → None 交自动检测
    ("", None),               # 空串 → None
])
def test_configure_normalizes_language(raw, expected):
    """服务层把上游 language 归一成引擎规范名，避免非法 hint 击穿引擎抛 Unsupported language。"""
    s = StreamSession("sid", FakeSVAD(), MagicMock(), None,
                      ThreadPoolExecutor(max_workers=1), asyncio.Semaphore(1))
    s.configure({"audio_fs": 16000, "language": raw})
    assert s.language == expected


# ─── 空帧 / 长静音 / flush 容错 ───

async def test_empty_frame_skips_vad():
    svad = FakeSVAD()
    s, asr, ex = _make_session(svad)
    try:
        assert await _collect(s.feed_audio(b"")) == []
        assert svad.calls == 0                      # 空帧不喂 VAD
    finally:
        ex.shutdown(wait=False)


async def test_idle_buffer_trimmed_during_silence():
    # 无 VAD 事件（长静音）时缓冲应被裁剪，防止无界增长
    svad = FakeSVAD()                               # 永不产出事件
    s, asr, ex = _make_session(svad)
    try:
        for _ in range(10):
            await _collect(s.feed_audio(_pcm_ms(1000)))   # 共 10s 静音
        assert s.buffer.end_ms == 10000
        assert s.buffer.end_ms - s.buffer.base_ms <= 5000  # 仅保留回溯余量
    finally:
        ex.shutdown(wait=False)


async def test_flush_survives_vad_final_failure():
    # VAD final 冲刷抛异常时，仍应冲刷未闭合句的剩余缓冲
    class RaisingFinalSVAD(FakeSVAD):
        def flush(self):
            raise RuntimeError("vad boom")

    svad = RaisingFinalSVAD(events_by_call={0: [{"type": "start", "start": 0, "end": None}]})
    s, asr, ex = _make_session(svad)
    try:
        await _collect(s.feed_audio(_pcm_ms(800)))
        flushed = await _collect(s.flush())
        assert len(flushed) == 1
        assert flushed[0]["type"] == "final" and flushed[0]["start"] == 0
    finally:
        ex.shutdown(wait=False)


# ─── AudioBuffer ───

def test_audio_buffer_slice_and_drop():
    buf = AudioBuffer(16000)
    buf.append(np.arange(16000, dtype=np.float32))   # 0..1000ms
    buf.append(np.arange(16000, dtype=np.float32))   # 1000..2000ms
    assert buf.end_ms == 2000
    assert buf.slice_ms(0, 1000).shape[0] == 16000
    assert buf.slice_ms(1000, 2000).shape[0] == 16000

    buf.drop_until_ms(1000)
    assert buf.base_ms == 1000
    assert buf.slice_ms(1000, 2000).shape[0] == 16000


def test_audio_buffer_chunked_append_and_cross_chunk_slice():
    # 分块存储：多次 append 后跨块切片/裁剪结果与单块语义一致
    buf = AudioBuffer(16000)
    for _ in range(10):
        buf.append(np.ones(1600, dtype=np.float32))  # 10 × 100ms
    assert buf.end_ms == 1000
    assert buf.slice_ms(0, 1000).shape[0] == 16000
    assert buf.slice_ms(250, 750).shape[0] == 8000   # 跨块切片

    buf.drop_until_ms(500)
    assert buf.base_ms == 500
    buf.append(np.zeros(1600, dtype=np.float32))     # drop 后继续追加
    assert buf.end_ms == 1100
    assert buf.slice_ms(500, 1100).shape[0] == 9600


def test_audio_buffer_drop_all_then_append():
    buf = AudioBuffer(16000)
    buf.append(np.ones(1600, dtype=np.float32))
    buf.drop_until_ms(100)                           # 全量释放
    assert buf.base_ms == 100 and buf.end_ms == 100
    assert buf.slice_ms(0, 100).shape[0] == 0
    buf.append(np.ones(1600, dtype=np.float32))
    assert buf.end_ms == 200
    assert buf.slice_ms(100, 200).shape[0] == 1600


# ─── 说话人分离（fake speaker engine，不触真模型）───

class FakeSpeakerEngine:
    """按调用序号返回脚本化 embedding（默认恒为说话人 0）。"""

    def __init__(self, vec_indices=None):
        self.vec_indices = vec_indices or []
        self.calls = 0

    def embed_segment(self, seg):
        i = self.vec_indices[self.calls] if self.calls < len(self.vec_indices) else 0
        self.calls += 1
        v = np.zeros(192, dtype=np.float32)
        v[i] = 1.0
        return v


class BoomSpeakerEngine:
    def embed_segment(self, seg):
        raise RuntimeError("speaker boom")


async def test_final_carries_speaker_label():
    svad = FakeSVAD(events_by_call={
        0: [{"type": "complete", "start": 0, "end": 3000}],
        1: [{"type": "complete", "start": 3000, "end": 6000}],
    })
    s, asr, ex = _make_session(svad, speaker=FakeSpeakerEngine(vec_indices=[0, 1]))
    try:
        m0 = await _collect(s.feed_audio(_pcm_ms(3000)))
        m1 = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert m0[0]["speaker"] == "A"
        assert m1[0]["speaker"] == "B"      # 不相似 → 新说话人
    finally:
        ex.shutdown(wait=False)


async def test_same_speaker_keeps_label():
    svad = FakeSVAD(events_by_call={
        0: [{"type": "complete", "start": 0, "end": 3000}],
        1: [{"type": "complete", "start": 3000, "end": 6000}],
    })
    s, asr, ex = _make_session(svad, speaker=FakeSpeakerEngine())  # 恒同一向量
    try:
        m0 = await _collect(s.feed_audio(_pcm_ms(3000)))
        m1 = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert m0[0]["speaker"] == "A" and m1[0]["speaker"] == "A"
    finally:
        ex.shutdown(wait=False)


async def test_speaker_engine_failure_degrades():
    svad = FakeSVAD(events_by_call={0: [{"type": "complete", "start": 0, "end": 3000}]})
    s, asr, ex = _make_session(svad, speaker=BoomSpeakerEngine())
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert len(msgs) == 1                # final 正常产出
        assert msgs[0]["text"] == "hi"
        assert "speaker" not in msgs[0]      # 仅丢标签
        assert msgs[0]["warnings"] == ["diarize"]
    finally:
        ex.shutdown(wait=False)


async def test_no_speaker_engine_no_field():
    svad = FakeSVAD(events_by_call={0: [{"type": "complete", "start": 0, "end": 3000}]})
    s, asr, ex = _make_session(svad)         # 未注入
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert "speaker" not in msgs[0]
    finally:
        ex.shutdown(wait=False)


async def test_short_segment_unlabeled_when_no_cluster():
    # 首段 < SPEAKER_MIN_SEG_MS（默认 1500）：无簇可挂靠 → 不标注、不建簇
    svad = FakeSVAD(events_by_call={0: [{"type": "complete", "start": 0, "end": 1000}]})
    s, asr, ex = _make_session(svad, speaker=FakeSpeakerEngine())
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(1000)))
        assert "speaker" not in msgs[0]
        assert len(s._spk_cluster.centroids) == 0
    finally:
        ex.shutdown(wait=False)


async def test_configure_resets_cluster_state():
    svad = FakeSVAD(events_by_call={
        0: [{"type": "complete", "start": 0, "end": 3000}],
        1: [{"type": "complete", "start": 0, "end": 3000}],
    })
    s, asr, ex = _make_session(svad, speaker=FakeSpeakerEngine(vec_indices=[0, 1]))
    try:
        await _collect(s.feed_audio(_pcm_ms(3000)))
        s.configure({"audio_fs": 16000})     # 重新配置 → 质心状态清零
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert msgs[0]["speaker"] == "A"     # 不同向量仍是 A（新会话首位说话人）
    finally:
        ex.shutdown(wait=False)


def test_backend_speaker_capability_and_release():
    vad = VADEngine()
    vad._model = MagicMock()
    asr = MagicMock()
    asr.capabilities = BackendCapabilities(word_timestamps=False)

    b_on = VadOfflineBackend(asr, vad, None, speaker=FakeSpeakerEngine())
    assert b_on.capabilities["speaker_labels"] is True
    sess = b_on.create_session("x")
    sess.configure({"audio_fs": 16000})
    assert sess._spk_cluster is not None
    sess._scene_window_log.append((0, 1000, {}, -20.0))
    b_on.release(sess)
    assert not sess._scene_window_log and sess.buffer is None and sess._svad is None
    assert sess._spk_cluster is None         # 会话域状态随释放清空
    b_on.shutdown()

    b_off = VadOfflineBackend(asr, vad, None)
    assert b_off.capabilities["speaker_labels"] is False
    sess2 = b_off.create_session("y")
    sess2.configure({"audio_fs": 16000})
    assert sess2._spk_cluster is None
    b_off.shutdown()


# ─── 声纹识别联动（fake SpeakerService）───

class FakeSpeakerStore:
    """仅提供缓存失效信号（真 store 的 cache_version 语义：写后自增）+ 占位名分配。"""

    def __init__(self):
        self.cache_version = 0
        self._seq = 0

    def alloc_auto_name(self):
        self._seq += 1
        return f"说话人_{self._seq:02d}"


class FakeSpeakerService:
    """按调用序号返回脚本化识别结果（None=unknown）+ 记录登记调用。"""

    def __init__(self, names=("张三",), merge_hit_name=None):
        self.names = list(names)
        self.calls = 0
        self.store = FakeSpeakerStore()
        self.enrolled = []                  # [(name, dur, consent, source)]
        self.merged = []                    # [(name, dur)]：enroll_or_merge 命中既有的合并记录
        self._merge_hit_name = merge_hit_name   # 非 None → 显式登记走"命中既有"合并分支

    def map_clusters(self, clusters, *, id_threshold=None, id_margin=None, failed_labels=None):
        name = self.names[self.calls] if self.calls < len(self.names) else self.names[-1]
        self.calls += 1
        if name is None:
            return [{"label": clusters[0]["label"], "speaker_id": None,
                     "name": None, "score": None}]
        return [{"label": clusters[0]["label"], "speaker_id": "x" * 32,
                 "name": name, "score": 0.6}]

    def enroll_cluster(self, name, centroid, dur_sec, consent, source="manual"):
        self.enrolled.append((name, dur_sec, consent, source))
        self.store.cache_version += 1
        return f"id-{len(self.enrolled):04d}"

    def enroll_or_merge_cluster(self, name, centroid, dur_sec, *,
                                id_threshold, id_margin, consent):
        if self._merge_hit_name is not None:        # 命中既有：合并，不新建
            self.merged.append((name, dur_sec))
            return {"speaker_id": "x" * 32, "name": self._merge_hit_name,
                    "matched_existing": True}
        sid = self.enroll_cluster(name, centroid, dur_sec, consent=consent, source="manual")
        return {"speaker_id": sid, "name": name, "matched_existing": False}


def _three_finals_svad():
    return FakeSVAD(events_by_call={
        0: [{"type": "complete", "start": 0, "end": 3000}],
        1: [{"type": "complete", "start": 3000, "end": 6000}],
        2: [{"type": "complete", "start": 6000, "end": 9000}],
    })


async def test_final_carries_speaker_name():
    service = FakeSpeakerService()
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert msgs[0]["speaker"] == "A"
        assert msgs[0]["speaker_name"] == "张三"
    finally:
        ex.shutdown(wait=False)


async def test_cluster_cache_avoids_requery():
    """缓存失效=计数翻倍：同簇 3 个 final 只查 2 次（count 1→查，2≥2×1→查，3<4→缓存）。"""
    service = FakeSpeakerService()
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        for _ in range(3):
            msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
            assert msgs[0]["speaker_name"] == "张三"
        assert service.calls == 2
    finally:
        ex.shutdown(wait=False)


async def test_unknown_then_hit_progression():
    """早期 unknown → 质心稳定后命中（以最新 final 为准，不回改历史）。"""
    service = FakeSpeakerService(names=(None, "张三"))
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        m0 = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert "speaker_name" not in m0[0]               # 首查 unknown
        m1 = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert m1[0]["speaker_name"] == "张三"           # 计数翻倍重查命中
    finally:
        ex.shutdown(wait=False)


async def test_cache_busts_on_store_version_change():
    """声纹库 cache_version 变化即时失效会话缓存——外部登记/改名无需等计数翻倍。"""
    service = FakeSpeakerService(names=(None, None, "张三"))
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        await _collect(s.feed_audio(_pcm_ms(3000)))      # count=1 查（unknown）
        await _collect(s.feed_audio(_pcm_ms(3000)))      # count=2≥2×1 翻倍重查（unknown）
        assert service.calls == 2
        service.store.cache_version += 1                 # 模拟外部登记入库
        m = await _collect(s.feed_audio(_pcm_ms(3000)))  # count=3<4，本应走缓存
        assert service.calls == 3                        # ver 变化触发重查
        assert m[0]["speaker_name"] == "张三"
    finally:
        ex.shutdown(wait=False)


async def test_identify_off_no_name_no_query():
    service = FakeSpeakerService()
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=False)
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert "speaker_name" not in msgs[0]
        assert service.calls == 0
    finally:
        ex.shutdown(wait=False)


async def test_identify_without_service_no_name():
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               identify=True)           # 未注入 service
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert msgs[0]["speaker"] == "A"
        assert "speaker_name" not in msgs[0]
    finally:
        ex.shutdown(wait=False)


async def test_identify_service_error_degrades():
    class BoomService:
        store = FakeSpeakerStore()

        def map_clusters(self, clusters, *, id_threshold=None, id_margin=None, failed_labels=None):
            raise RuntimeError("db boom")

    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=BoomService(), identify=True)
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert msgs[0]["speaker"] == "A"                 # 匿名标签不受影响
        assert msgs[0]["warnings"] == ["identify_speakers"]
        assert "speaker_name" not in msgs[0]
    finally:
        ex.shutdown(wait=False)


def test_backend_speaker_identification_capability():
    vad = VADEngine()
    vad._model = MagicMock()
    asr = MagicMock()
    asr.capabilities = BackendCapabilities(word_timestamps=False)

    b = VadOfflineBackend(asr, vad, None, speaker=FakeSpeakerEngine(),
                          speaker_service=FakeSpeakerService())
    assert b.capabilities["speaker_identification"] is True
    b.shutdown()

    b2 = VadOfflineBackend(asr, vad, None, speaker=FakeSpeakerEngine())
    assert b2.capabilities["speaker_identification"] is False
    b2.shutdown()

    # 仅 service 无 speaker 引擎：识别不可用（依赖分离标签）
    b3 = VadOfflineBackend(asr, vad, None, speaker_service=FakeSpeakerService())
    assert b3.capabilities["speaker_identification"] is False
    b3.shutdown()


# ─── 声纹 UUID 回传 + 实时登记（本特性）───

async def test_final_carries_speaker_id_when_requested():
    service = FakeSpeakerService()
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    s.configure({"audio_fs": 16000, "identify_speakers": True, "return_speaker_id": True})
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert msgs[0]["speaker_name"] == "张三"
        assert msgs[0]["speaker_id"] == "x" * 32          # 命中即回传 uuid
    finally:
        ex.shutdown(wait=False)


async def test_speaker_id_withheld_without_flag():
    service = FakeSpeakerService()
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)   # return_speaker_id 默认关
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert msgs[0]["speaker_name"] == "张三"          # 真名仍带
        assert "speaker_id" not in msgs[0]                # uuid 未请求则不回传
    finally:
        ex.shutdown(wait=False)


async def test_stream_auto_enroll_unmatched(monkeypatch):
    import app.config as cfg
    monkeypatch.setattr(cfg, "STREAM_SPEAKER_AUTO_ENROLL", True)
    monkeypatch.setattr(cfg, "SPEAKER_AUTO_ENROLL_MIN_SEC", 2.0)
    service = FakeSpeakerService(names=(None,))            # 永远 unknown
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    s.configure({"audio_fs": 16000, "identify_speakers": True, "return_speaker_id": True})
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))   # 3s ≥ 2s 门槛 → 自动登记
        assert len(service.enrolled) == 1
        assert service.enrolled[0][3] == "auto"              # source=auto
        assert msgs[0]["speaker_id"].startswith("id-")
        assert msgs[0]["speaker_name"].startswith("说话人_")
    finally:
        ex.shutdown(wait=False)


async def test_stream_auto_enroll_skipped_below_threshold(monkeypatch):
    import app.config as cfg
    monkeypatch.setattr(cfg, "STREAM_SPEAKER_AUTO_ENROLL", True)
    monkeypatch.setattr(cfg, "SPEAKER_AUTO_ENROLL_MIN_SEC", 10.0)
    service = FakeSpeakerService(names=(None,))
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        msgs = await _collect(s.feed_audio(_pcm_ms(3000)))   # 3s < 10s → 不登记
        assert service.enrolled == []
        assert "speaker_id" not in msgs[0]
    finally:
        ex.shutdown(wait=False)


async def test_stream_auto_enroll_off_by_default(monkeypatch):
    import app.config as cfg
    monkeypatch.setattr(cfg, "STREAM_SPEAKER_AUTO_ENROLL", False)
    monkeypatch.setattr(cfg, "SPEAKER_AUTO_ENROLL_MIN_SEC", 2.0)
    service = FakeSpeakerService(names=(None,))
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        await _collect(s.feed_audio(_pcm_ms(3000)))
        assert service.enrolled == []                        # 开关关 → 不自动登记
    finally:
        ex.shutdown(wait=False)


@pytest.mark.parametrize("scores,override", [
    ((0.30,), {"speaker_id_threshold": 0.0}),
    ((0.75, 0.72), {"speaker_id_margin": 0.0}),
])
@pytest.mark.parametrize("identify", [None, False, True])
async def test_enroll_respects_effective_identification_settings(monkeypatch, scores, override, identify):
    """识别关闭时，已提示忽略的参数不能让手动登记把新模板并入旧档案。"""
    monkeypatch.setattr("app.config.SPEAKER_ID_THRESHOLD", 0.45)
    monkeypatch.setattr("app.config.SPEAKER_ID_MARGIN", 0.10)
    monkeypatch.setattr("app.config.STREAM_SPEAKER_AUTO_ENROLL", True)
    monkeypatch.setattr("app.config.SPEAKER_AUTO_ENROLL_MIN_SEC", 3)
    store = SpeakerStore(":memory:", "test")
    speaker = FakeSpeakerEngine()
    s, _, ex = _make_session(_three_finals_svad(), speaker=speaker,
                             speaker_service=SpeakerService(store, speaker, None))
    try:
        # 测试引擎输出第一个单位向量，库中各向量首项即为与它的余弦相似度。
        ids = []
        for i, score in enumerate(scores):
            vector = np.zeros(192, dtype=np.float32)
            vector[0], vector[i + 1] = score, np.sqrt(1 - score ** 2)
            ids.append(store.enroll_speaker(f"原有{i}", None, [vector], [3.0], consent=True))
        msg = dict(override)
        if identify is not None:
            msg["identify_speakers"] = identify
        assert s.configure(msg) == ([] if identify else list(override))
        final, = await _collect(s.feed_audio(_pcm_ms(3000)))
        assert final.get("speaker_name") == ("原有0" if identify else None)
        assert store.speaker_count == len(ids)
        ack = await s.handle_enroll({"label": final["speaker"], "name": "新说话人", "consent": True})
        assert ack["matched_existing"] is bool(identify)
        assert (ack["speaker_id"] == ids[0]) is bool(identify)
        assert store.speaker_count == len(ids) + (0 if identify else 1)
        assert len(store.get_speaker(ids[0])["templates"]) == (2 if identify else 1)
    finally:
        ex.shutdown(wait=True)
        store.close()


async def test_handle_enroll_explicit():
    service = FakeSpeakerService(names=(None,))               # 未命中，靠显式登记
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    s.configure({"audio_fs": 16000, "identify_speakers": True, "return_speaker_id": True})
    try:
        await _collect(s.feed_audio(_pcm_ms(3000)))           # 建簇 A
        ack = await s.handle_enroll({"label": "A", "name": "李四", "consent": True})
        assert ack["label"] == "A" and ack["name"] == "李四"
        assert ack["speaker_id"].startswith("id-")
        assert service.enrolled[-1][0] == "李四"
        assert service.enrolled[-1][3] == "manual"            # 显式登记=manual
        # 会话缓存即时写入新身份（后续同簇 final 据此带名/id）
        assert s._spk_name_cache["A"]["speaker_id"] == ack["speaker_id"]
        assert s._spk_name_cache["A"]["name"] == "李四"
    finally:
        ex.shutdown(wait=False)


async def test_handle_enroll_rejects_no_consent_and_unknown_label():
    service = FakeSpeakerService()
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        await _collect(s.feed_audio(_pcm_ms(3000)))           # 建簇 A
        with pytest.raises(ValueError):
            await s.handle_enroll({"label": "A", "name": "李四", "consent": False})
        with pytest.raises(ValueError):
            await s.handle_enroll({"label": "Z", "name": "王五", "consent": True})
        with pytest.raises(ValueError):
            await s.handle_enroll({"label": "A", "name": "  ", "consent": True})
        assert service.enrolled == []                         # 校验失败一律不入库
    finally:
        ex.shutdown(wait=False)


# ─── 评审修复：登记质量门槛 + 自动登记幂等 + 短段不计时长 ───

async def test_handle_enroll_rejects_short_sample(monkeypatch):
    import app.config as cfg
    monkeypatch.setattr(cfg, "SPEAKER_ENROLL_MIN_SEC", 3.0)
    svad = FakeSVAD(events_by_call={0: [{"type": "complete", "start": 0, "end": 2000}]})
    service = FakeSpeakerService(names=(None,))
    s, asr, ex = _make_session(svad, speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        await _collect(s.feed_audio(_pcm_ms(2000)))           # 簇 A 仅 2.0s 有效语音
        with pytest.raises(ValueError):
            await s.handle_enroll({"label": "A", "name": "李四", "consent": True})
        assert service.enrolled == []                         # 不足门槛 → 不入库
    finally:
        ex.shutdown(wait=False)


async def test_auto_enroll_idempotent_per_session(monkeypatch):
    """缓存失效重查后 identify 仍未命中，也不二次自动登记同一簇（幂等守卫）。"""
    import app.config as cfg
    monkeypatch.setattr(cfg, "STREAM_SPEAKER_AUTO_ENROLL", True)
    monkeypatch.setattr(cfg, "SPEAKER_AUTO_ENROLL_MIN_SEC", 2.0)
    service = FakeSpeakerService(names=(None, None, None))    # 永远 unknown，逼出重查
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        for _ in range(3):                                    # 同一说话人多段，触发缓存失效重查
            await _collect(s.feed_audio(_pcm_ms(3000)))
        assert len(service.enrolled) == 1                     # 仅首次自动登记，重查不再重复
    finally:
        ex.shutdown(wait=False)


async def test_short_segment_not_counted_in_dur(monkeypatch):
    """短段（< min_seg）只挂靠不建簇，不应计入自动登记时长门槛。"""
    import app.config as cfg
    monkeypatch.setattr(cfg, "STREAM_SPEAKER_AUTO_ENROLL", True)
    monkeypatch.setattr(cfg, "SPEAKER_AUTO_ENROLL_MIN_SEC", 2.0)
    # 首段 3000ms 建簇 A 并自动登记（dur 已过门槛）——单独验证短段不灌水更直接：
    svad = FakeSVAD(events_by_call={
        0: [{"type": "complete", "start": 0, "end": 1800}],   # 建簇（≥1500）
        1: [{"type": "complete", "start": 1800, "end": 2000}],  # 200ms 短段，仅挂靠
    })
    service = FakeSpeakerService(names=(None, None))
    s, asr, ex = _make_session(svad, speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        await _collect(s.feed_audio(_pcm_ms(1800)))
        await _collect(s.feed_audio(_pcm_ms(200)))
        # 仅 1800ms 计入（短段 200ms 不计）；门槛 2000ms 未达 → 不自动登记
        assert s._spk_dur_ms.get("A", 0) == 1800
        assert service.enrolled == []
    finally:
        ex.shutdown(wait=False)


async def test_handle_enroll_merges_into_existing(monkeypatch):
    """显式登记命中既有说话人 → 合并（追加模板）而非重复建档，返回既有名 + matched_existing。"""
    import app.config as cfg
    monkeypatch.setattr(cfg, "SPEAKER_ENROLL_MIN_SEC", 3.0)
    service = FakeSpeakerService(names=(None,), merge_hit_name="张三")
    s, asr, ex = _make_session(_three_finals_svad(), speaker=FakeSpeakerEngine(),
                               speaker_service=service, identify=True)
    try:
        await _collect(s.feed_audio(_pcm_ms(3000)))           # dur 3.0 满足门槛
        ack = await s.handle_enroll({"label": "A", "name": "李四", "consent": True})
        assert ack["matched_existing"] is True
        assert ack["name"] == "张三"                          # 命中既有，返回既有名
        assert service.merged and not service.enrolled        # 走合并、未新建
    finally:
        ex.shutdown(wait=False)


async def test_disconnect_preserves_inference_slot_until_worker_finishes():
    import threading

    started = threading.Event()
    finish = threading.Event()
    vad = FakeSVAD({0: [{"type": "complete", "start": 0, "end": 500}]})
    session, asr, executor = _make_session(vad)

    def slow_request(*args):
        started.set()
        finish.wait(5)
        return ASRResult("done")

    asr.transcribe_array.side_effect = slow_request
    consumer = asyncio.create_task(_collect(session.feed_audio(_pcm_ms(500))))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer
        assert session._asr_sem.locked()
        finish.set()
        await asyncio.wait_for(session._asr_sem.acquire(), timeout=2)
    finally:
        finish.set()
        executor.shutdown()


@pytest.mark.parametrize("mode,expected", [("remote", False), ("standard", True)])
def test_vad_offline_language_capability(mode, expected):
    vad = VADEngine()
    vad._model = MagicMock()
    backend = VadOfflineBackend(MagicMock(), vad, mode=mode)
    try:
        assert backend.capabilities["languages_auto"] is expected
    finally:
        backend.shutdown()
