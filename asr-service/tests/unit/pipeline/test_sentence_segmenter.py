"""app/pipeline/sentence_segmenter.py 单元测试。

覆盖以下分句规则：标点强/弱切、停顿强/弱切、说话人切换强切、
处理块边界标点软化、max_segment 上限二次切、英文句点保护（小数/.env/缩写）、
词级与无词级两条定时路径、concat 不变量。
"""
import pytest

from app.pipeline.sentence_segmenter import (
    segment_sentences,
    dedupe_contiguous_boundaries,
    _is_sentence_end_at,
    _is_english_period_end,
)


def _w(text, s, e):
    return {"text": text, "start": s, "end": e}


# ─── 标点切句 ─────────────────────────────────────────────────────────

def test_internal_sentence_punct_splits():
    chunk = {"start": 0.0, "end": 1.0, "text": "你好。再见。",
             "words": [_w("你", 0.0, 0.2), _w("好", 0.2, 0.4),
                       _w("再", 0.5, 0.7), _w("见", 0.7, 0.9)]}
    segs = segment_sentences([chunk])
    assert [s["text"] for s in segs] == ["你好。", "再见。"]
    assert segs[0]["start"] == 0.0 and segs[0]["end"] == 0.4
    assert segs[1]["start"] == 0.5 and segs[1]["end"] == 0.9
    assert "".join(s["text"] for s in segs) == chunk["text"]   # concat 不变量


def test_comma_not_split_by_default():
    chunk = {"start": 0.0, "end": 1.0, "text": "你好，世界。",
             "words": [_w("你", 0.0, 0.2), _w("好", 0.2, 0.4),
                       _w("世", 0.5, 0.7), _w("界", 0.7, 0.9)]}
    segs = segment_sentences([chunk])
    assert [s["text"] for s in segs] == ["你好，世界。"]   # 逗号默认不断句


# ─── 停顿切句 ─────────────────────────────────────────────────────────

def test_long_gap_between_chunks_splits_without_punct():
    chunks = [{"start": 0.0, "end": 2.0, "text": "前半"},
              {"start": 3.0, "end": 5.0, "text": "后半"}]   # gap 1.0s >= 0.8
    segs = segment_sentences(chunks)
    assert [s["text"] for s in segs] == ["前半", "后半"]
    assert segs[0]["start"] == 0.0 and segs[1]["start"] == 3.0


def test_long_word_gap_inside_chunk_splits():
    chunk = {"start": 0.0, "end": 5.0, "text": "前半后半",
             "words": [_w("前", 0.0, 1.0), _w("半", 1.0, 2.0),
                       _w("后", 3.0, 4.0), _w("半", 4.0, 5.0)]}  # 内部 1.0s 间隙
    segs = segment_sentences([chunk])
    assert [s["text"] for s in segs] == ["前半", "后半"]


def test_long_pause_keeps_s5_sentence_spacing():
    # S5 长音频的长停顿处不保留单独的空白，短停顿处保留原有空格。
    chunk = {"start": 0, "end": 4, "text": "First. Second. Third.",
             "words": [_w("First", .1, .6), _w("Second", 1.6, 2), _w("Third", 2.2, 3)]}
    parts = []
    segments = segment_sentences([chunk], transcript_parts=parts)
    assert [s["text"] for s in segments] == ["First.", "Second.", " Third."]
    assert "".join(parts) == "First.Second. Third."


def test_short_gap_does_not_split():
    chunks = [{"start": 0.0, "end": 2.0, "text": "前半"},
              {"start": 2.1, "end": 4.0, "text": "后半"}]   # gap 0.1s < 0.8，无标点
    segs = segment_sentences(chunks)
    assert [s["text"] for s in segs] == ["前半后半"]


# ─── 说话人切换 ───────────────────────────────────────────────────────

def test_speaker_change_splits_and_keeps_labels():
    chunks = [{"start": 0.0, "end": 3.0, "text": "甲说的话", "speaker": "A"},
              {"start": 3.0, "end": 6.0, "text": "乙说的话", "speaker": "B"}]  # 紧邻但换人
    segs = segment_sentences(chunks)
    assert [s["text"] for s in segs] == ["甲说的话", "乙说的话"]
    assert [s["speaker"] for s in segs] == ["A", "B"]


def test_no_speaker_no_field():
    segs = segment_sentences([{"start": 0.0, "end": 1.0, "text": "无人"}])
    assert "speaker" not in segs[0]


# ─── 处理块边界标点软化 ───────────────────────────────────────────────

def test_chunk_boundary_punct_softened_when_adjacent_same_speaker():
    # 块末"。"但下一块紧邻、同说话人 → 视为模型按块产生的伪标点，不切
    chunks = [{"start": 0.0, "end": 5.0, "text": "这句被处理块切断了前半。", "speaker": "A"},
              {"start": 5.0, "end": 8.0, "text": "其实后半还在继续。", "speaker": "A"}]
    segs = segment_sentences(chunks)
    assert len(segs) == 1
    assert segs[0]["text"] == "这句被处理块切断了前半。其实后半还在继续。"


def test_chunk_boundary_punct_kept_when_real_pause():
    # 块末"。"且块间有停顿 → 真句末，切开
    chunks = [{"start": 0.0, "end": 5.0, "text": "第一句话。", "speaker": "A"},
              {"start": 6.0, "end": 9.0, "text": "第二句话。", "speaker": "A"}]  # gap 1.0s
    segs = segment_sentences(chunks)
    assert [s["text"] for s in segs] == ["第一句话。", "第二句话。"]


# ─── max_segment 上限（仅显式给定时）───────────────────────────────────

def test_max_segment_subsplit_at_commas():
    chunk = {"start": 0.0, "end": 6.2, "text": "甲，乙，丙。",
             "words": [_w("甲", 0.0, 2.0), _w("乙", 2.0, 4.0), _w("丙", 4.0, 6.2)]}
    assert segment_sentences([chunk]) == [
        {"start": 0.0, "end": 6.2, "text": "甲，乙，丙。",
         "words": chunk["words"]}]                                   # 默认不切
    segs = segment_sentences([chunk], max_segment=5)
    assert [s["text"] for s in segs] == ["甲，", "乙，", "丙。"]       # 超 5s → 逗号细切


def test_max_segment_avoids_isolating_zero_duration_tails():
    words = [_w("甲", 0, 0.8), _w("乙", 0.8, 1.3), _w("丙", 1.3, 1.3),
             _w("丁", 1.7, 1.7), _w("戊", 1.7, 1.7),
             _w("己", 1.7, 2.5), _w("庚", 2.5, 3), _w("辛", 3.4, 3.4)]
    chunk = {"start": 0, "end": 3.4, "text": "甲乙丙丁戊，己庚辛。", "words": words}
    segs = segment_sentences([chunk], max_segment=1.5)
    assert [s["text"] for s in segs] == ["甲", "乙丙丁戊，", "己", "庚辛。"]
    assert all(0 < s["end"] - s["start"] <= 1.5 for s in segs)
    assert [w for s in segs for w in s["words"]] == words


@pytest.mark.parametrize(("text", "times", "expected"), [
    ("甲乙，丙。", [(0, 0.8), (0.8, 1.4), (1.7, 1.7)], ["甲乙，", "丙。"]),
    ("甲乙丙。", [(0, 0.2), (0.2, 1.5), (1.8, 1.8)], ["甲乙", "丙。"]),
    ("甲乙丙。", [(0, 1.4), (1.4, 1.4), (1.8, 1.8)], ["甲乙", "丙。"]),
])
def test_zero_duration_tail_cannot_cross_clause_or_exceed_limit(text, times, expected):
    words = [_w(c, *span) for c, span in zip("甲乙丙", times)]
    segs = segment_sentences([{"start": 0, "end": times[-1][1], "text": text, "words": words}],
                             max_segment=1.5)
    assert [s["text"] for s in segs] == expected
    assert segs[-1]["start"] == segs[-1]["end"] == times[-1][1]


def test_max_segment_time_slice_when_no_punct():
    words = [_w(str(i), 0.3 * i, 0.3 * (i + 1)) for i in range(10)]
    chunk = {"start": 0.0, "end": 3.0, "text": "0123456789", "words": words}
    segs = segment_sentences([chunk], max_segment=1.0)
    assert len(segs) >= 2
    assert all((s["end"] - s["start"]) <= 1.0 + 0.05 for s in segs)
    assert "".join(s["text"] for s in segs) == "0123456789"


# ─── 英文句点 ─────────────────────────────────────────────────────────

def test_english_period_splits():
    chunk = {"start": 0.0, "end": 4.0, "text": "Hello world. Open the file now."}
    segs = segment_sentences([chunk])
    assert [s["text"] for s in segs] == ["Hello world.", " Open the file now."]


def test_english_period_no_space_before_capital():
    assert _is_sentence_end_at("back.In", 4) is True       # back.In（无空格）


def test_english_period_protects_decimal_and_dotfile_and_abbrev():
    assert _is_english_period_end("3.14", 1) is False       # 小数
    assert _is_english_period_end(".env", 0) is False       # 点开头 token
    assert _is_english_period_end("e.g. yes", 1) is False   # 单字母缩写


# ─── 无词级时间戳：比例估时 + 内部标点仍切 ────────────────────────────

def test_no_words_proportional_timing_and_internal_split():
    chunk = {"start": 10.0, "end": 14.0, "text": "上半句。下半句。"}
    segs = segment_sentences([chunk])
    assert [s["text"] for s in segs] == ["上半句。", "下半句。"]
    assert segs[0]["start"] == pytest.approx(10.0)
    assert segs[1]["end"] == pytest.approx(14.0)
    assert segs[0]["end"] == pytest.approx(segs[1]["start"], abs=1e-6)
    assert "words" not in segs[0]


# ─── 失败标记 / 空输入 ────────────────────────────────────────────────

def test_failure_mark_isolated():
    chunks = [{"start": 0.0, "end": 1.0, "text": "正常一句。"},
              {"start": 1.0, "end": 2.0, "text": "[识别失败]"},
              {"start": 2.0, "end": 3.0, "text": "又一句。"}]
    segs = segment_sentences(chunks)
    assert [s["text"] for s in segs] == ["正常一句。", "[识别失败]", "又一句。"]


@pytest.mark.parametrize(("left", "right", "expected"), [
    ("110", "220", "110 220"), ("call", "dispatch", "call dispatch"), ("前文", "后文", "前文后文"),
])
def test_full_text_separates_successful_chunks_across_failures(left, right, expected):
    texts = [left, "[识别失败]", "[识别失败]", right]
    chunks = [{"start": i, "end": i + 1, "text": text} for i, text in enumerate(texts)]
    parts = []
    segments = segment_sentences(chunks, transcript_parts=parts)
    assert "".join(parts) == expected
    assert segments == chunks


def test_empty_and_blank_input():
    assert segment_sentences([]) == []
    assert segment_sentences([{"start": 0, "end": 1, "text": "   "}]) == []


# ─── 边界重复去重（处理块拦腰切断的产物）──────────────────────────────

def test_boundary_dedupe_removes_repeated_word():
    # 截图问题：长语音被 force-split 切块，边界词"面前"被两侧各识别一次（前块带 split_after）
    chunks = [{"start": 0.0, "end": 5.0, "text": "但是这些字如果摆在你们面前。", "split_after": True},
              {"start": 5.0, "end": 8.0, "text": "面前，你们很容易认出来。"}]
    deduped = dedupe_contiguous_boundaries(chunks)
    assert deduped[0]["text"] == "但是这些字如果摆在你们"
    assert deduped[1]["text"] == "面前，你们很容易认出来。"
    # 端到端：重组为一句且无重复
    segs = segment_sentences(chunks)
    assert [s["text"] for s in segs] == ["但是这些字如果摆在你们面前，你们很容易认出来。"]


def test_boundary_dedupe_skipped_across_real_gap():
    # 有静音间隙（VAD 边界）→ 不是时长切块产物 → 不去重，保留口语重复
    chunks = [{"start": 0.0, "end": 5.0, "text": "好的面前。"},
              {"start": 5.6, "end": 8.0, "text": "面前再说。"}]   # gap 0.6s
    deduped = dedupe_contiguous_boundaries(chunks)
    assert [c["text"] for c in deduped] == ["好的面前。", "面前再说。"]


def test_boundary_dedupe_ignores_single_char_overlap():
    # 单字重叠（"没"/"没有"）不去重，避免误删合法内容
    chunks = [{"start": 0.0, "end": 2.0, "text": "现在还没。"},
              {"start": 2.0, "end": 4.0, "text": "没有人认出"}]
    deduped = dedupe_contiguous_boundaries(chunks)
    assert [c["text"] for c in deduped] == ["现在还没。", "没有人认出"]


def test_boundary_dedupe_trims_words():
    chunks = [
        {"start": 0.0, "end": 4.0, "text": "摆在面前", "split_after": True,
         "words": [_w("摆", 0, 1), _w("在", 1, 2), _w("面", 2, 3), _w("前", 3, 4)]},
        {"start": 4.0, "end": 8.0, "text": "面前你们",
         "words": [_w("面", 4, 5), _w("前", 5, 6), _w("你", 6, 7), _w("们", 7, 8)]},
    ]
    deduped = dedupe_contiguous_boundaries(chunks)
    assert deduped[0]["text"] == "摆在"
    assert [w["text"] for w in deduped[0]["words"]] == ["摆", "在"]
    assert deduped[0]["end"] == 2          # end 同步回退到保留词
    assert deduped[1]["text"] == "面前你们"


def test_boundary_dedupe_drops_fully_duplicated_chunk():
    chunks = [{"start": 0.0, "end": 3.0, "text": "好的", "split_after": True},
              {"start": 3.0, "end": 6.0, "text": "好的我明白。"}]
    deduped = dedupe_contiguous_boundaries(chunks)
    assert [c["text"] for c in deduped] == ["好的我明白。"]


def test_boundary_dedupe_requires_split_after():
    # 修复 #1：无 split_after 标记（自然连续/重叠语音）→ 不去重，保留合法重复词
    chunks = [{"start": 0.0, "end": 2.0, "text": "我觉得好好"},   # 无 split_after
              {"start": 2.0, "end": 4.0, "text": "好好学习"}]
    deduped = dedupe_contiguous_boundaries(chunks)
    assert [c["text"] for c in deduped] == ["我觉得好好", "好好学习"]   # "好好" 不被误删


def test_boundary_dedupe_skips_fail_mark():
    # 修复 #2：去重不得吃掉 [识别失败] 相邻真实文本（标记字符不参与内容去重）
    chunks = [{"start": 0.0, "end": 3.0, "text": "我们来识别", "split_after": True},
              {"start": 3.0, "end": 4.0, "text": "[识别失败]"}]
    deduped = dedupe_contiguous_boundaries(chunks)
    assert [c["text"] for c in deduped] == ["我们来识别", "[识别失败]"]


def test_segment_clamps_corrupt_word_timestamp():
    # 修复 #3：损坏的词级 end（远超音频时长）被钳制到最后一块 end，不跑飞
    chunk = {"start": 0.0, "end": 1.0, "text": "你好",
             "words": [_w("你", 0.0, 0.2), _w("好", 0.2, 999.0)]}
    segs = segment_sentences([chunk])
    assert segs[0]["end"] <= 1.0


def test_max_segment_time_slice_no_empty_segments():
    # 修复 #4：短文本/长时长 + 显式 max_segment → 时间切片不产空文本段
    segs = segment_sentences([{"start": 0.0, "end": 10.0, "text": "啊"}], max_segment=2)
    assert all(s["text"].strip() for s in segs)
    assert "".join(s["text"] for s in segs) == "啊"


def test_english_abbreviation_not_split():
    # 修复 #5：常见缩写（Mr./Dr./etc.）不被英文句点误切
    segs = segment_sentences([{"start": 0.0, "end": 4.0, "text": "Mr. Lee left. He is gone."}])
    assert [s["text"] for s in segs] == ["Mr. Lee left.", " He is gone."]


def test_english_single_letter_sentence_end_splits():
    # 修复 #6：真实单字母句末（Plan A.）应正常切句
    segs = segment_sentences([{"start": 0.0, "end": 4.0, "text": "Plan A. Then go."}])
    assert [s["text"] for s in segs] == ["Plan A.", " Then go."]


def test_adjacent_chunks_keep_partial_alignment_local():
    chunks = [
        {"text": "你好", "start": 0.0, "end": 1.0,
         "words": [{"text": "你好", "start": 0.0, "end": 1.0}]},
        {"text": "世界", "start": 1.0, "end": 2.0},
    ]
    segments = segment_sentences(chunks)
    assert [s["text"] for s in segments] == ["你好", "世界"]
    assert segments[0]["words"] == chunks[0]["words"]
    assert "words" not in segments[1]
