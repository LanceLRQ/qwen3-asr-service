from types import SimpleNamespace
from unittest.mock import Mock

import pytest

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
