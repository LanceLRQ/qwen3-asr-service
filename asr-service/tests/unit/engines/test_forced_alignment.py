from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from app.engines.forced_alignment import ForcedAlignment, resolve_words, valid_words


@pytest.mark.parametrize(("token", "start", "end", "valid"), [
    ("hello", 1.0, 1.5, True),
    ("other", 1.0, 1.5, False),
    ("hello", 0.9, 1.5, False),
    ("hello", 1.5, 1.0, False),
    ("hello", 1.0, float("nan"), False),
    ("hello", 1.0, 2.1, False),
])
def test_verified_backend_words_take_priority(token, start, end, valid):
    words = [{"text": token, "start": start, "end": end}]
    aligner = Mock()
    aligner.align.return_value = [{"text": "hello", "start": 0.1, "end": 0.8}]
    result = resolve_words("hello!", words, 1, 2, aligner, "chunk.wav", "English")
    if valid:
        assert result is words
        aligner.align.assert_not_called()
    else:
        assert result == [{"text": "hello", "start": 1.1, "end": 1.8}]
        aligner.align.assert_called_once_with("chunk.wav", "hello!", "English")


def test_merged_hyphens_keep_backend_times_and_source_spelling():
    words = [{"text": "uptodate", "start": 1.0, "end": 1.5},
             {"text": "uptodate", "start": 1.5, "end": 2.0}]
    aligner = Mock()
    result = resolve_words("“up-to-date”, uptodate.", words, 1, 2, aligner, "chunk.wav", "en")
    assert result == [dict(words[0], text="up-to-date"), words[1]]
    assert words[0]["text"] == "uptodate"
    aligner.align.assert_not_called()


def test_merged_punctuation_preserves_repeated_numbers_and_source_spelling():
    text = "“7,654”, 7654 v3.8.2 can't—stop."
    tokens = ["7654", "7654", "v382", "can'tstop"]
    words = [{"text": token, "start": i, "end": i + 0.5} for i, token in enumerate(tokens)]
    aligner = Mock()
    result = resolve_words(text, words, 0, 4, aligner, "chunk.wav", "en")
    assert result == [dict(words[0], text="7,654"), words[1], dict(words[2], text="v3.8.2"),
                      dict(words[3], text="can't—stop")]
    assert [w["text"] for w in words] == tokens
    aligner.align.assert_not_called()


@pytest.mark.parametrize(("text", "token", "end"), [
    ("1,234", "134", 1),
    ("src/new/lib", "srclib", 1),
    ("src/ lib", "srclib", 1),
    ("src/\u200blib", "srclib", 1),
    ("can't-stop", "cantstop", 1),
    ("x+y =", "xy", 1),
    ("x$y", "xy", 1),
    ("3.14", "314", 1.1),
])
def test_merged_punctuation_requires_full_coverage_and_valid_times(text, token, end):
    words = [{"text": token, "start": 0, "end": end}]
    assert not valid_words(text, words, 0, 1)


@pytest.mark.parametrize(("text", "start", "end"), [
    ("go x-ray now", 0.4, 0.8),
    ("go x-new-ray", 0.4, 0.8),
    ("go x ray", 0.4, 0.8),
    ("go x. ray", 0.4, 0.8),
    ("go x-ray", 0.2, 0.8),
    ("go x-ray", 0.4, 1.1),
])
def test_hyphen_recovery_cannot_hide_missing_words_or_bad_times(text, start, end):
    words = [{"text": "go", "start": 0, "end": 0.3},
             {"text": "xray", "start": start, "end": end}]
    assert resolve_words(text, words, 0, 1, None, "chunk.wav", "en") is None


def _local_aligner(step_ms, *words):
    model = Mock(timestamp_segment_time=step_ms)
    model.get_supported_languages.return_value = ["english"]
    items = [SimpleNamespace(text=text, start_time=start, end_time=end) for text, start, end in words]
    model.align.return_value = [SimpleNamespace(items=items)]
    return ForcedAlignment(model)


@pytest.mark.parametrize(("step_ms", "offset", "end", "local_start", "local_end", "expected_start"), [
    (80.0, 0, 4.7, 4.64, 4.72, 4.64),
    (50, 1.023, 2.012, 0.95, 1.0, 1.973),
])
def test_last_local_tick_is_clipped_to_audio_end(step_ms, offset, end, local_start, local_end, expected_start):
    aligner = _local_aligner(step_ms, ("go", 0, 0.4), ("on", local_start, local_end))
    assert resolve_words("go on!", None, offset, end, aligner, "clip.wav", "en") == [
        {"text": "go", "start": offset, "end": round(offset + 0.4, 3)},
        {"text": "on", "start": expected_start, "end": end},
    ]


@pytest.mark.parametrize(("step_ms", "end", "start", "stop"), [
    (80, 0.96, 0.88, 1.04),  # 片尾正好在刻度上
    (80, 1, 0.96, 1.12),     # 多跨一格
    (80, 1, 0.96, 1.03),     # 终点不是刻度
    (80, 1, 1, 1.04),
    (80, 1, 1.01, 1.04),
    (40, 1, 0.96, 1.04),
    (None, 1, 0.96, 1.04),
    (0, 1, 0.96, 1.04),
    (-80, 1, 0.96, 1.04),
    (float("inf"), 1, 0.96, 1.04),
    (float("nan"), 1, 0.96, 1.04),
])
def test_local_overrun_requires_first_partial_tick(step_ms, end, start, stop):
    aligner = _local_aligner(step_ms, ("go", start, stop))
    assert resolve_words("go", None, 0, end, aligner, "clip.wav", "en") is None


@pytest.mark.parametrize("first", [("no", 0, 0.4), ("go", 0, 1.04), ("go", 0.48, 0.4)])
def test_last_tick_cannot_hide_invalid_words(first):
    aligner = _local_aligner(80, first, ("on", 0.96, 1.04))
    assert resolve_words("go on", None, 0, 1, aligner, "clip.wav", "en") is None


def test_backend_and_unknown_aligner_overruns_stay_invalid():
    words = [{"text": "go", "start": 0.96, "end": 1.04}]
    assert not valid_words("go", words, 0, 1)
    unknown = Mock()
    unknown.model.timestamp_segment_time = 80
    unknown.align.return_value = words
    assert resolve_words("go", words, 0, 1, unknown, "clip.wav", "en") is None
    local = _local_aligner(80, ("go", 0.08, 0.8))
    assert resolve_words("go", words, 0, 1, local, "clip.wav", "en") == [
        {"text": "go", "start": 0.08, "end": 0.8},
    ]


def test_unsupported_language_and_empty_text_skip_inference():
    model = Mock()
    model.get_supported_languages.return_value = ["english"]
    aligner = ForcedAlignment(model)
    for text, lang in [("你好", "zh"), ("", "en"), ("Hello", None)]:
        assert resolve_words(text, None, 0, 1, aligner, "chunk.wav", lang) is None
    model.align.assert_not_called()


def test_inference_error_preserves_text_and_drops_unusable_words():
    model = SimpleNamespace(align=Mock(side_effect=RuntimeError("failed")))
    assert resolve_words("你好", None, 0, 1, model, "chunk.wav", "Chinese") is None


def test_oversized_chunk_does_not_reach_independent_aligner():
    aligner = Mock()
    assert resolve_words("long", None, 10, 191, aligner, "long.wav", "en") is None
    aligner.align.assert_not_called()


@pytest.mark.parametrize(("step_ms", "stop", "recovered", "as_path"), [
    (80, 1.12, 1.04, False),
    (50, 1.05, 1.0, True),
])
def test_tail_retry_adds_one_silent_tick_to_alignment_only(tmp_path, step_ms, stop, recovered, as_path):
    pcm = np.full(15824, 0.25, dtype=np.float32)  # 0.989 秒
    audio = (pcm, 16000)
    if as_path:
        path = tmp_path / "clip.wav"
        sf.write(path, pcm, 16000)
        original = path.read_bytes()
        audio = str(path)
    first = ("go", 0, 0.4)
    aligner = _local_aligner(step_ms, first, ("on", 0.8, stop))
    retry = _local_aligner(step_ms, first, ("on", 0.8, recovered))
    aligner.model.align.side_effect = [aligner.model.align.return_value, retry.model.align.return_value]
    assert resolve_words("go on!", None, 1.023, 2.012, aligner, audio, "en") == [
        {"text": "go", "start": 1.023, "end": 1.423},
        {"text": "on", "start": 1.823, "end": 2.012},
    ]
    padded, rate = aligner.model.align.call_args.kwargs["audio"]
    assert rate == 16000
    np.testing.assert_array_equal(padded, np.pad(pcm, (0, step_ms * 16)))
    assert pcm.shape == (15824,) and np.all(pcm == 0.25)
    if as_path:
        assert path.read_bytes() == original


@pytest.mark.parametrize(("first", "last"), [
    (("go", 0, 0.32), ("on", 0.8, 1.04)),
    (("go", 0, 0.4), ("on", 0.88, 1.04)),
    (("go", 0, 0.4), ("up", 0.8, 1.04)),
    (("go", 0, 0.4), ("on", 0.8, 1.12)),
    (("go", 0, 0.4), ("on", 0.8, 0.96)),
])
def test_tail_retry_requires_only_end_to_move_to_original_boundary(first, last):
    aligner = _local_aligner(80, ("go", 0, 0.4), ("on", 0.8, 1.12))
    retry = _local_aligner(80, first, last)
    aligner.model.align.side_effect = [aligner.model.align.return_value, retry.model.align.return_value]
    audio = (np.zeros(16000, dtype=np.float32), 16000)
    assert resolve_words("go on", None, 0, 1, aligner, audio, "en") is None
    assert aligner.model.align.call_count == 2


@pytest.mark.parametrize(("duration", "frames", "start", "stop"), [
    (1, 16000, 0.8, 1.11),  # 终点不在模型刻度上
    (1, 16000, 1.04, 1.12),
    (1, 16800, 0.8, 1.12),  # 输出边界在下一块起点，不能用音频尾部确认
    (180, 180 * 16000, 179.92, 180.08),
])
def test_ineligible_overrun_does_not_retry(duration, frames, start, stop):
    audio = (np.zeros(frames, dtype=np.float32), 16000)
    aligner = _local_aligner(80, ("go", start, stop))
    assert resolve_words("go", None, 0, duration, aligner, audio, "en") is None
    assert aligner.model.align.call_count == 1


def test_unknown_aligner_cannot_retry_even_with_grid_and_pcm():
    audio = (np.zeros(16000, dtype=np.float32), 16000)
    aligner = Mock()
    aligner.model.timestamp_segment_time = 80
    aligner.align.return_value = [{"text": "go", "start": 0.8, "end": 1.12}]
    assert resolve_words("go", None, 0, 1, aligner, audio, "en") is None
    assert aligner.align.call_count == 1
