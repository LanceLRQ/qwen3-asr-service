"""网页和兼容层共用相同的秒级输入与逐字符字幕预期。"""
import json
from pathlib import Path

from app.api.compat.mappers import result_to_srt, result_to_vtt


def test_web_subtitle_fixture():
    fixture = Path(__file__).parents[2] / "webui" / "fixtures" / "subtitles.json"
    for case in json.loads(fixture.read_text(encoding="utf-8")):
        assert result_to_srt(case["segments"]) == case["srt"], case["name"]
        assert result_to_vtt(case["segments"]) == case["vtt"], case["name"]
