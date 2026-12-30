"""app/runtime/speaker_cluster.py 单元测试（合成 embedding，不触模型）。

在线：归簇分支（建簇/挂靠/短段/上限）；离线：AHC/谱聚类分支、阈值语义（spike 勘误锁定）、
小簇并入、近簇合并、首现重排。只测逻辑，不测真实音频精度（实施方案 §4 铁律）。
"""
import numpy as np
import pytest

from app.runtime.speaker_cluster import (
    CLUSTER_LINE,
    OnlineSpeakerClusterer,
    _merge_close_clusters,
    cluster_offline,
    speaker_label,
)

RNG = np.random.default_rng(42)
DIM = 192


def unit(i: int) -> np.ndarray:
    v = np.zeros(DIM, dtype=np.float32)
    v[i] = 1.0
    return v


def around(center: np.ndarray, scale: float = 0.01) -> np.ndarray:
    v = center + RNG.normal(scale=scale, size=DIM).astype(np.float32)
    return v / np.linalg.norm(v)


def mix(a: np.ndarray, b: np.ndarray, wa: float, wb: float) -> np.ndarray:
    v = wa * a + wb * b
    return v / np.linalg.norm(v)


# ─── speaker_label ───

def test_speaker_label_alphabet_and_overflow():
    assert speaker_label(0) == "A"
    assert speaker_label(25) == "Z"
    assert speaker_label(26) == "Z1"
    assert speaker_label(27) == "Z2"


# ─── OnlineSpeakerClusterer ───

def test_online_first_segment_creates_a():
    oc = OnlineSpeakerClusterer(threshold=0.5)
    assert oc.assign(unit(0), 3000) == "A"
    assert len(oc.centroids) == 1


def test_online_similar_joins_and_updates_centroid():
    oc = OnlineSpeakerClusterer(threshold=0.5)
    oc.assign(unit(0), 3000)
    before = oc.centroid_of("A").copy()
    assert oc.assign(around(unit(0)), 3000) == "A"
    assert len(oc.centroids) == 1
    assert not np.allclose(oc.centroid_of("A"), before)  # 质心已计数加权更新
    assert np.isclose(np.linalg.norm(oc.centroid_of("A")), 1.0, atol=1e-5)


def test_online_dissimilar_creates_new_cluster():
    oc = OnlineSpeakerClusterer(threshold=0.5)
    oc.assign(unit(0), 3000)
    assert oc.assign(unit(1), 3000) == "B"
    assert len(oc.centroids) == 2


def test_online_short_segment_attaches_without_update():
    oc = OnlineSpeakerClusterer(threshold=0.5, min_seg_ms=1500)
    assert oc.assign(unit(0), 500) is None  # 无簇可挂靠 → None，且不建簇
    assert len(oc.centroids) == 0
    oc.assign(unit(0), 3000)
    before = oc.centroid_of("A").copy()
    assert oc.assign(around(unit(0)), 500) == "A"  # 挂靠成功
    assert np.allclose(oc.centroid_of("A"), before)  # 质心不更新
    assert oc.assign(unit(1), 500) is None  # 相似度不够 → 不建簇返回 None
    assert len(oc.centroids) == 1


def test_online_max_speakers_assigns_nearest():
    oc = OnlineSpeakerClusterer(threshold=0.5, max_speakers=2)
    oc.assign(unit(0), 3000)
    oc.assign(unit(1), 3000)
    label = oc.assign(mix(unit(0), unit(2), 0.4, 0.9), 3000)  # 与 A 最近但低于 τ
    assert label == "A"
    assert len(oc.centroids) == 2  # 不再建簇


def test_online_centroid_of_unknown_label():
    oc = OnlineSpeakerClusterer()
    oc.assign(unit(0), 3000)
    assert oc.centroid_of("B") is None
    assert oc.centroid_of("?") is None


# ─── cluster_offline：分支与边界 ───

def test_offline_empty_and_single():
    assert cluster_offline(np.zeros((0, DIM))).shape == (0,)
    assert cluster_offline(unit(0)[np.newaxis]).tolist() == [0]


def test_offline_ahc_three_clusters_first_appearance_order():
    embs = np.stack(
        [around(unit(0)) for _ in range(6)]
        + [around(unit(1)) for _ in range(6)]
        + [around(unit(2)) for _ in range(5)]
    )
    assert len(embs) < CLUSTER_LINE  # AHC 分支
    labels = cluster_offline(embs)
    assert labels.tolist() == [0] * 6 + [1] * 6 + [2] * 5  # 首现重排：A=先开口


def test_offline_interleaved_speakers():
    embs = np.stack([around(unit(i % 2)) for i in range(12)])
    labels = cluster_offline(embs)
    assert labels.tolist() == [i % 2 for i in range(12)]


def test_offline_ahc_threshold_semantics():
    # spike 勘误锁定：按相似度而非距离判定是否并簇
    close = np.stack([around(unit(0)) for _ in range(6)]
                     + [around(mix(unit(0), unit(1), 1.0, 1.0)) for _ in range(6)])
    assert len(np.unique(cluster_offline(close))) == 1  # 簇间相似度 ≈0.71 → 并

    far = np.stack([around(unit(0)) for _ in range(6)]
                   + [around(mix(unit(0), unit(1), 0.2, 0.98)) for _ in range(6)])
    assert len(np.unique(cluster_offline(far))) == 2  # 簇间相似度 ≈0.2 → 分


def test_offline_similar_voices_keep_two_speakers():
    # S7 的两种相近音色在 0.43 左右，单人含噪片段仍有 0.48。
    voice = unit(0)
    other = mix(voice, unit(1), 0.43, np.sqrt(1 - 0.43 ** 2))
    same = mix(voice, unit(2), 0.48, np.sqrt(1 - 0.48 ** 2))
    assert cluster_offline(np.stack([voice, voice, other, other, voice, voice])).tolist() == [0, 0, 1, 1, 0, 0]
    assert cluster_offline(np.stack([voice, voice, same, same])).tolist() == [0] * 4


def test_offline_disconnected_repetitions_use_voice_similarity():
    # 每种发音重复二十次，近邻只含副本，同一人的发音在图上也不连通。
    voices = [unit(0), unit(1), mix(unit(0), unit(2), 0.6, 0.8)]
    embs = np.tile(voices, (20, 1))
    assert cluster_offline(embs).tolist() == [0, 1, 0] * 20
    assert cluster_offline(embs, max_speakers=1).tolist() == [0] * len(embs)


def test_offline_connected_turns_survive_an_unrelated_speaker():
    # 过渡窗连接了前两人。第三人是独立分量，不应把前两人压成同一质心。
    rng = np.random.default_rng(42)
    a, b, c = [unit(i) + rng.normal(0, 0.01, (20, DIM)) for i in range(3)]
    embs = np.vstack([a, (unit(0) + unit(1)) / 2, b, c])
    embs /= np.linalg.norm(embs, axis=1, keepdims=True)
    labels = cluster_offline(embs)
    assert labels[:20].tolist() == [0] * 20
    assert labels[21:].tolist() == [1] * 20 + [2] * 20


def test_offline_minor_cluster_absorbed():
    embs = np.stack(
        [around(unit(0)) for _ in range(10)]
        + [around(unit(1)) for _ in range(10)]
        + [around(unit(2)) for _ in range(3)]  # 小簇（≤4 窗）
    )
    labels = cluster_offline(embs)
    assert len(np.unique(labels)) == 2
    assert set(labels[20:]) <= {0, 1}  # 小簇成员并入大簇


def test_short_turn_survives_longer_second_speaker(make_wav):
    from types import SimpleNamespace
    from app import config
    from app.pipeline.offline_auxiliary import diarize_audio

    # 第一个人有三窗，首尾窗不共享音频。第二个人说得更久，最后有一扇孤立噪声窗。
    voices = [unit(0)] * 3 + [unit(1)] * 5 + [unit(2)]
    engine = SimpleNamespace(embed_windows=lambda wav, windows: np.stack(voices))
    diar = diarize_audio(engine, make_wav(7.5), [(0, 7500)], config, None)
    assert diar.labels_in_order == ["A", "B"]
    assert diar.label_for(0, 1.5) == "A"
    assert diar.label_for(6, 7.5) == "B"


def test_short_turn_requires_independent_matching_audio():
    embs = np.stack([unit(0)] * 5 + [unit(1)] * 3)
    windows = [(i * .75, i * .75 + 1.5) for i in range(len(embs))]
    assert cluster_offline(embs, windows=windows).tolist() == [0] * 5 + [1] * 3
    assert cluster_offline(embs).tolist() == [0] * 8
    assert cluster_offline(embs[:-1], windows=windows[:-1]).tolist() == [0] * 7
    # 中间窗使三窗平均相似度足以归簇，但首尾两个独立窗不互相支持。
    embs[-1] = mix(unit(1), unit(2), .3, .95)
    embs[-2] = mix(embs[-3], embs[-1], 1, 1)
    assert cluster_offline(embs, windows=windows).tolist() == [0] * 8


def test_offline_spectral_branch_two_clusters():
    embs = np.stack(
        [around(unit(0)) for _ in range(30)] + [around(unit(1)) for _ in range(30)]
    )
    assert len(embs) >= CLUSTER_LINE  # 谱聚类分支
    labels = cluster_offline(embs)
    assert labels.tolist() == [0] * 30 + [1] * 30


def test_offline_spectral_single_speaker():
    embs = np.stack([around(unit(0)) for _ in range(45)])
    labels = cluster_offline(embs)
    assert labels.tolist() == [0] * 45


def test_offline_spectral_arpack_failure_degrades_single(monkeypatch):
    """ARPACK 不收敛（病态拉普拉斯）→ 降级单说话人，不向上抛异常吞掉整文件标签。"""
    import scipy.sparse.linalg as sla

    def boom(*args, **kwargs):
        raise sla.ArpackNoConvergence("ARPACK 未收敛", np.array([]), np.array([]))

    monkeypatch.setattr(sla, "eigsh", boom)
    embs = np.stack([around(unit(0)) for _ in range(45)])
    labels = cluster_offline(embs)
    assert labels.tolist() == [0] * 45


# ─── 后处理 ───

def test_merge_close_clusters_by_centroid_similarity():
    a = [around(unit(0)) for _ in range(5)]
    b = [around(mix(unit(0), unit(1), 0.97, 0.24)) for _ in range(5)]  # 质心相似度 ≈0.97
    labels = _merge_close_clusters(np.array([0] * 5 + [1] * 5), np.stack(a + b))
    assert len(np.unique(labels)) == 1

    c = [around(unit(1)) for _ in range(5)]  # 质心相似度 ≈0
    labels2 = _merge_close_clusters(np.array([0] * 5 + [1] * 5), np.stack(a + c))
    assert len(np.unique(labels2)) == 2
