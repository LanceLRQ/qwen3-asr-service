import pytest

from app.utils.validation import normalize_request


@pytest.mark.parametrize("language, expected", [
    ("zh", "Chinese"), ("zh-CN", "Chinese"), ("Chinese", "Chinese"),
    ("unknown", None), (None, None),
])
def test_defaults_and_language(language, expected):
    assert normalize_request(language=language) == {
        "language": expected, "identify_speakers": False, "options": {},
    }


@pytest.mark.parametrize("name", ["with_words", "with_punc", "diarize"])
@pytest.mark.parametrize("value", [None, True, False])
def test_optional_switches(name, value):
    assert normalize_request(**{name: value})["options"] == (
        {} if value is None else {name: value})


@pytest.mark.parametrize("segment, threshold, margin", [(1, 0, 1), (30, 1, 0)])
def test_boundaries_and_identification(segment, threshold, margin):
    opts = dict(max_segment=segment, speaker_id_threshold=threshold, speaker_id_margin=margin,
                return_speaker_id=True, scene_preset="meeting")
    assert normalize_request(identify_speakers=True, **opts) == {
        "language": None, "identify_speakers": True, "options": opts,
    }


@pytest.mark.parametrize("name, value", [
    ("with_punc", "false"), ("with_words", 1), ("diarize", 0),
    ("identify_speakers", None), ("return_speaker_id", "true"),
    ("language", 1), ("scene_preset", []),
    ("max_segment", 0), ("max_segment", 31), ("max_segment", 1.5),
    ("max_segment", True), ("max_segment", "2"),
    ("speaker_id_threshold", -0.1), ("speaker_id_threshold", 1.1),
    ("speaker_id_margin", float("nan")), ("speaker_id_margin", "0.3"),
    ("speaker_id_margin", False),
])
def test_python_rejects_invalid_values(name, value):
    with pytest.raises(ValueError, match=name):
        normalize_request(**{name: value})
