"""句子级分句（accurate sentence segmentation）。

将受 MAX_SEGMENT_DURATION 限制的 ASR 处理块重组为句子。分句时综合以下信号：

  - 标点：句末标点（。！？!?;； 及句末英文句点 .）为强切；子句标点（，、,）为弱切
  - 停顿：词/块间静音 >= long_pause 为强切，>= short_pause 为弱切
  - 说话人切换：强切
  - 最大句长：仅当显式给定 max_segment 时，作为输出上限触发弱切→硬切兜底
  - 保护：小数（3.14）、点开头 token（.env）、单字母缩写（e.g.）不被英文句点误切

关键设计——处理切块时长与句子边界解耦：
落在"处理切块边界"上的句末标点，只有在伴随停顿或说话人切换时才算真句末；否则视为模型
按块产生的伪标点（软边界，不切），避免把固定的处理切块边界（如 5s）变成句子边界。

输入 chunks（按时间顺序），每个为 dict：
    {"start": float秒, "end": float秒, "text": str,
     "words": [{"text","start","end"}, ...] | None,   # 可选，词级时间戳
     "speaker": str | None}                            # 可选，块级说话人

输出句子级 segments（同形），其中 start/end 为绝对秒，words/speaker 视有无透传。
"""
import logging
import math
import re

from app import config as cfg

logger = logging.getLogger(__name__)

_CLOSING = "”’」』》）】)]}\"'"
_SENTENCE_PUNCT = "。！？!?;；"   # 句末标点（中英）
_CLAUSE_PUNCT = "，,、"          # 子句标点（超长句弱切点）
_FAIL_MARK = "[识别失败]"

# 常见英文缩写（小写）：句点前 token 命中时不视为句末，避免 Mr./Dr./etc. 误切
_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "st", "sr", "jr", "inc", "ltd", "co",
    "etc", "vs", "no", "vol", "fig", "dept", "approx", "eg", "ie", "al",
}


def chunk_separator(left, right):
    """独立识别块交界处的英文单词需要一个空格。"""
    boundary = left[-1:] + right[:1]
    return " " if len(boundary) == 2 and boundary.isascii() and boundary.isalnum() else ""


def segment_sentences(chunks, *, max_segment=None,
                      long_pause_ms=None, short_pause_ms=None, dedupe=True, transcript_parts=None):
    """把 ASR 处理块重组为句子级 segments。max_segment 为 None/0 时不按时长切。

    transcript_parts 接收最终输出段的全文片段，只在独立块的英文词界补空格。
    dedupe=True 时先去除"处理块被拦腰切断"导致的边界重复识别（仅作用于紧邻块边界，
    见 dedupe_contiguous_boundaries）。
    """
    chunks = [c for c in chunks if (c.get("text") or "").strip()]
    if not chunks:
        return []
    if dedupe:
        chunks = dedupe_contiguous_boundaries(chunks)
        if not chunks:
            return []
    # 物理 sanity 上限：句子 end 不应超过最后一块的 end（块 end 取自 offset+duration，可靠），
    # 用于钳制对齐器损坏/回退的词级时间戳（与是否按时长切句解耦）。
    audio_end = max((float(c["end"]) for c in chunks), default=0.0)
    long_pause = (cfg.SENTENCE_LONG_PAUSE_MS if long_pause_ms is None else long_pause_ms) / 1000.0
    short_pause = (cfg.SENTENCE_SHORT_PAUSE_MS if short_pause_ms is None else short_pause_ms) / 1000.0

    sentences = []
    buf = None   # 当前累积句：{text, words(list|None), start, end, speaker}

    def flush():
        nonlocal buf
        if buf is not None:
            sentences.append(buf)
            buf = None

    def append_piece(piece, hard_after, separator):
        nonlocal buf
        # 局部对齐失败时将缺词片段单独输出，保留相邻片段的有效词时间。
        if buf is not None and bool(buf["words"]) != bool(piece["words"]):
            flush()
        if buf is None:
            buf = {
                "text": piece["text"],
                "separator": separator,
                "words": list(piece["words"]) if piece["words"] else None,
                "start": piece["start"],
                "end": piece["end"],
                "speaker": piece.get("speaker"),
            }
        else:
            buf["text"] += separator + piece["text"]
            if piece["words"]:
                buf["words"].extend(piece["words"])
            buf["end"] = max(buf["end"], piece["end"])
        if hard_after:
            flush()

    prev = None
    for ci, chunk in enumerate(chunks):
        text = chunk["text"]
        speaker = chunk.get("speaker")

        # 失败标记块：独立成句，两侧强切，不并入相邻句
        if text.strip() == _FAIL_MARK:
            flush()
            sentences.append({"text": text, "words": None,
                              "start": float(chunk["start"]), "end": float(chunk["end"]),
                              "speaker": speaker})
            # 保留前一个成功块，全文跳过失败段后仍需判断英文和数字的分隔。
            continue

        # 进入本块前：跨块长停顿 / 说话人切换 → 先把已累积句强切
        if prev is not None and buf is not None:
            gap = float(chunk["start"]) - float(prev["end"])
            if gap >= long_pause or _speaker_changed(prev.get("speaker"), speaker):
                flush()

        pieces = _split_chunk_pieces(chunk, long_pause)
        nxt = chunks[ci + 1] if ci + 1 < len(chunks) else None
        for k, piece in enumerate(pieces):
            separator = chunk_separator(prev["text"], text) if prev and k == 0 else ""
            if k < len(pieces) - 1:
                # 块内片段：以内部句末标点 / 长停顿结尾 → 强切
                append_piece(piece, hard_after=True, separator=separator)
            else:
                append_piece(piece, hard_after=_chunk_end_is_hard(
                    piece, chunk, nxt, speaker, long_pause, short_pause), separator=separator)
        prev = chunk
    flush()

    if max_segment:
        sentences = _apply_max_segment(sentences, float(max_segment), short_pause)

    out = []
    for s in sentences:
        if not s["text"].strip():
            continue                                 # 跳过空文本段（时间切片取整可能产生）
        start = float(s["start"])
        end = min(float(max(s["end"], start)), audio_end)   # 钳制损坏时间戳到音频末尾
        start = min(start, end)                             # 保证 start <= end（防损坏 start 反转）
        seg = {"start": round(start, 3), "end": round(end, 3), "text": s["text"]}
        if s.get("words"):
            seg["words"] = s["words"]
        if s.get("speaker") is not None:
            seg["speaker"] = s["speaker"]
        out.append(seg)
        if transcript_parts is not None and s["text"] != _FAIL_MARK:
            transcript_parts.append(s.get("separator", "") + s["text"])
    return out


# ─── 边界重复去重（处理块被拦腰切断的产物）────────────────────────────

def dedupe_contiguous_boundaries(chunks, *, gap_eps=0.05, min_overlap=2, max_overlap=20):
    """去除"长连续语音被强制二次切分（force-split）拦腰切断"造成的边界重复识别。

    超长连续语音段会在 _split_segments_to_chunks 中被强制切成多个子块，并在产生切点的
    子块上打 split_after 标记。切点落在词中时，边界词常被两侧各识别一次（如 "…面前。" +
    "面前，…"）。本函数仅在 **打了 split_after 的人为切点**（且两侧紧邻 gap<=gap_eps）上，
    把前一块尾部与后一块头部重复的"内容字串"（>=min_overlap 个 isalnum 字符，精确匹配）
    从前一块尾部连同其后随标点一并删除。

    只认 force-split 人为切点——自然连续/重叠的口语（"好好"、"对对对"）不带 split_after，
    永不被误删；失败标记 [识别失败] 块两侧边界一律跳过（其字符不应参与内容去重）。
    """
    out = [dict(c) for c in chunks]
    for i in range(len(out) - 1):
        a, b = out[i], out[i + 1]
        if not (a.get("text") and b.get("text")):
            continue
        if not a.get("split_after"):
            continue                                   # 仅 force-split 人为切点
        if a["text"].strip() == _FAIL_MARK or b["text"].strip() == _FAIL_MARK:
            continue                                   # 失败标记不参与内容去重
        if float(b["start"]) - float(a["end"]) > gap_eps:
            continue                                   # 仅紧邻
        overlap = _boundary_overlap(a["text"], b["text"], min_overlap, max_overlap)
        if overlap:
            _trim_tail_content(a, overlap)             # 删前块尾重复 + 其后随标点
    return [c for c in out if (c.get("text") or "").strip()]


def _boundary_overlap(a_text, b_text, min_overlap, max_overlap):
    """前块尾内容字串 == 后块头内容字串 的最长长度（内容字符数）；不足 min_overlap 返回 0。"""
    a_core = [ch for ch in a_text if ch.isalnum()]
    b_core = [ch for ch in b_text if ch.isalnum()]
    hi = min(len(a_core), len(b_core), max_overlap)
    for L in range(hi, min_overlap - 1, -1):
        if a_core[len(a_core) - L:] == b_core[:L]:
            return L
    return 0


def _trim_tail_content(chunk, n_content):
    """从块尾删除最后 n_content 个内容字符及其后随标点；词级时间戳同步裁剪。"""
    text = chunk["text"]
    idx = [k for k, ch in enumerate(text) if ch.isalnum()]
    keep_upto = 0 if n_content >= len(idx) else idx[len(idx) - n_content]
    chunk["text"] = text[:keep_upto].rstrip()
    words = chunk.get("words")
    if words:
        kept, removed = list(words), 0
        while kept and removed < n_content:
            w = kept.pop()
            removed += sum(1 for ch in w.get("text", "") if ch.isalnum()) or 1
        chunk["words"] = kept or None
        if kept:
            chunk["end"] = max(w["end"] for w in kept)


def _chunk_end_is_hard(piece, chunk, nxt, speaker, long_pause, short_pause):
    """块末片段是否强切：最后一块→是；否则需句末标点+短停顿/说话人切换，或长停顿/说话人切换。"""
    if nxt is None:
        return True
    gap = float(nxt["start"]) - float(chunk["end"])
    spk_change = _speaker_changed(speaker, nxt.get("speaker"))
    if has_sentence_punctuation(piece["text"]) and (gap >= short_pause or spk_change):
        return True              # 块末标点 + 真实停顿/换人 → 真句末
    return gap >= long_pause or spk_change   # 无标点也可被长停顿/换人切开


def split_speaker_turns(segments, diar):
    """同一句内的换人只在有明确窗口证据的词边界切开，保留原文中的标点与空格。"""
    for seg in segments:
        words = seg.get("words")
        if not words or len(words) < 2:
            yield seg
            continue
        if diar.label_for(words[0]["start"], words[-1]["end"], require_single=True) is not None:
            yield seg
            continue
        cuts = []
        previous = None
        for i, word in enumerate(words):
            label = diar.label_for(word["start"], word["end"], require_single=True)
            if label is None:
                continue
            if previous is not None and label != previous:
                cuts.append(i)
            previous = label
        if not cuts:
            yield seg
            continue
        yield from _word_slices(seg["text"], words, _word_positions(seg["text"], words), cuts)


def _word_slices(text, words, positions, cuts):
    """按词索引切原文，词间的标点和空格留在前段。"""
    first = start = 0
    for end in [*cuts, len(words)]:
        stop = positions[end] if end < len(words) else len(text)
        yield {"text": text[start:stop], "words": words[first:end],
               "start": words[first]["start"], "end": words[end - 1]["end"]}
        first, start = end, stop


def _speaker_changed(a, b) -> bool:
    return a is not None and b is not None and a != b


# ─── 块内切片（内部强切点）─────────────────────────────────────────────

def _split_chunk_pieces(chunk, long_pause):
    """把一个块的文本切成"内部强切片段"：内部句末标点 / 长词间隙之后切开。

    块末标点不在此切（由 _chunk_end_is_hard 决定），从而实现"处理块边界 ≠ 句子边界"。
    """
    text = chunk["text"]
    words = chunk.get("words") or None
    speaker = chunk.get("speaker")
    cs, ce = float(chunk["start"]), float(chunk["end"])
    n = len(text)

    positions = _word_positions(text, words) if words else None

    if words:
        # 每对相邻词之间只切一次，优先用句末标点，跳过落在词内的切点。
        spans = []
        start = 0
        punctuation = sentence_cuts(text)
        cut = next(punctuation, None)
        for i in range(1, len(words)):
            prev_end = positions[i - 1] + len(words[i - 1]["text"])
            while cut is not None and cut < prev_end:
                cut = next(punctuation, None)
            paused = words[i]["start"] - words[i - 1]["end"] >= long_pause
            if cut is not None and cut <= positions[i]:
                end = cut
            elif paused:
                end = positions[i]
            else:
                continue
            spans.append((start, end))
            # 长停顿处沿用原先的纯空白丢弃规则，左引号等符号随下句保留。
            start = positions[i] if paused and text[end:positions[i]].isspace() else end
        spans.append((start, n))
    else:
        spans = _spans(0, n, sentence_cuts(text))

    pieces = _pieces(text, words, positions, cs, ce, spans, speaker)
    return pieces or [{"text": text, "words": words, "start": cs, "end": ce, "speaker": speaker}]


# ─── max_segment 上限（仅显式给定时）──────────────────────────────────

def _apply_max_segment(sentences, max_seg, short_pause):
    """超过 max_seg 的句子：先按子句标点细切，仍超长且无标点的片段按时间硬切。"""
    out = []
    for s in sentences:
        if s["text"] == _FAIL_MARK or (s["end"] - s["start"]) <= max_seg:
            out.append(s)
            continue
        pieces = _subsplit(s, max_seg)
        if s.get("separator"):
            pieces[0]["separator"] = s["separator"]
        out.extend(pieces)
    return out


def split_long_words(text, words, max_seg):
    """超长句优先按词间逗号细切。单个词超过上限时保留其完整时间。"""
    positions = _word_positions(text, words)
    boundaries = [0]
    duration_cuts = []
    for i in range(1, len(words)):
        prev_end = positions[i - 1] + len(words[i - 1]["text"])
        gap = text[prev_end:positions[i]]
        if any(ch in _CLAUSE_PUNCT for ch in gap):
            boundaries.append(i)
        elif words[i]["end"] - words[boundaries[-1]]["start"] > max_seg:
            duration_cuts.append(len(boundaries))
            boundaries.append(i)
    boundaries.append(len(words))

    # 硬切孤立出零时长片段时，同一子句内给它留一个有时长的词，两侧才能按声音投票。
    for k in duration_cuts:
        left, cut, right = boundaries[k - 1:k + 2]
        end = words[right - 1]["end"]
        if words[cut]["start"] != end:
            continue
        timed = [i for i in range(left, cut) if words[i]["start"] < words[i]["end"]]
        if len(timed) >= 2 and end - words[timed[-1]]["start"] <= max_seg:
            boundaries[k] = timed[-1]
    return list(_word_slices(text, words, positions, boundaries[1:-1]))


def _subsplit(s, max_seg):
    text = s["text"]
    speaker = s.get("speaker")
    if s.get("words"):
        pieces = split_long_words(text, s["words"], max_seg)
        if speaker is not None:
            for piece in pieces:
                piece["speaker"] = speaker
        return pieces

    n = len(text)
    cuts = [i + 1 for i, ch in enumerate(text) if ch in _CLAUSE_PUNCT and i + 1 < n]
    raw = _pieces(text, None, None, s["start"], s["end"], _spans(0, n, cuts), speaker)
    final = []
    for p in raw:
        if (p["end"] - p["start"]) > max_seg * 1.5:
            final.extend(_time_slice(p, max_seg))
        else:
            final.append(p)
    return final


def _time_slice(p, max_seg):
    """无词时间的超长片段按字符比例分摊。"""
    dur = p["end"] - p["start"]
    text = p["text"]
    n = len(text)
    k = max(1, math.ceil(dur / max_seg))
    if n:
        k = min(k, n)                     # 切片数不超过字符数，杜绝空文本片段
    if k <= 1:
        return [p]
    out = []
    for j in range(k):
        c0 = round(n * j / k)
        c1 = n if j == k - 1 else round(n * (j + 1) / k)
        st = p["start"] + dur * j / k
        en = p["start"] + dur * (j + 1) / k
        out.append({"text": text[c0:c1], "words": None,
                    "start": st, "end": en, "speaker": p.get("speaker")})
    return out


# ─── 文本/标点工具 ────────────────────────────────────────────────────

def _pieces(text, words, positions, cs, ce, spans, speaker):
    """按字符区间切片，词级时间戳优先定位 start/end，无词时按字符比例估时。"""
    n = len(text)
    out = []
    for c0, c1 in spans:
        pw = [w for wi, w in enumerate(words) if c0 <= positions[wi] < c1] if words else None
        if pw:
            start = min(w["start"] for w in pw)
            end = max(w["end"] for w in pw)
        else:
            start = cs + (ce - cs) * (c0 / n) if n else cs
            end = cs + (ce - cs) * (c1 / n) if n else ce
            pw = None
        out.append({"text": text[c0:c1], "words": pw, "start": start, "end": end,
                    "speaker": speaker})
    return out


def _spans(lo, hi, cut_ends):
    """按升序切点（段结束位）把 [lo, hi) 切成平铺片段 [(s,e), ...]。"""
    spans, s = [], lo
    for c in cut_ends:
        if s < c <= hi:
            spans.append((s, c))
            s = c
    if s < hi:
        spans.append((s, hi))
    return spans


def _word_positions(full_text, words):
    """每词在 full_text 中的起始下标（贪心游标推进）；匹配不到以游标兜底，不抛错。"""
    positions, cursor = [], 0
    for w in words:
        t = w.get("text", "")
        idx = full_text.find(t, cursor) if t else -1
        if idx < 0:
            idx = cursor
        positions.append(idx)
        cursor = idx + len(t)
    return positions


def sentence_cuts(text):
    """连续句末符号和右引号、右括号留在前句。"""
    i = 0
    while i < len(text):
        if _is_sentence_end_at(text, i):
            i += 1
            while i < len(text) and text[i] in _SENTENCE_PUNCT + _CLOSING:
                i += 1
            yield i
        else:
            i += 1


def has_recognized_punctuation(text):
    """上游未声明标点能力时，句内的逗号也表明关闭请求无法生效。"""
    return any(ch in _CLAUSE_PUNCT or _is_sentence_end_at(text, i) for i, ch in enumerate(text))


def has_sentence_punctuation(text):
    t = text.rstrip().rstrip(_CLOSING).rstrip()
    return bool(t) and _is_sentence_end_at(t, len(t) - 1)


def _spoken_content(text):
    # 比较正文时允许恢复大小写、空白和标点，但保留数字内部的小数点。
    return re.sub(r"[\s，,。！？!?;；、]|(?<!\d)\.|\.(?!\d)", "", text).casefold()


def restore_punctuation(text, engine):
    """返回有完整句末标点的文本，补齐失败或未配置时由调用方保留原文。"""
    if has_sentence_punctuation(text):
        return text
    if engine is not None:
        try:
            restored = engine.restore(text)
            if (restored and has_sentence_punctuation(restored)
                    and _spoken_content(restored) == _spoken_content(text)):
                return restored
        except Exception:
            logger.warning("标点恢复失败，保留原文")
    return None


def _is_sentence_end_at(text, i):
    """text[i] 是否构成句末标点（含英文句点的保护判定）。"""
    ch = text[i]
    if ch in _SENTENCE_PUNCT:
        return True
    if ch == ".":
        return _is_english_period_end(text, i)
    return False


def _is_english_period_end(text, i):
    """英文句点 . 是否为句末：排除小数、点开头 token、常见缩写、无空格缩写（U.S）。"""
    if i == 0:
        return False
    prev = text[i - 1]
    if not prev.isalnum() and prev not in _CLOSING:
        return False                       # .env / 连续标点 / 句点前是空白
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if prev.isdigit() and nxt.isdigit():
        return False                       # 小数 3.14
    # 无空白紧接大写/中文：aligner 粘连（back.In，左 token>=2 字母）按句末切；
    # 单字母+紧接大写（U.S / A.B）→ 缩写内部，不切
    if (nxt.isupper() or _is_cjk(nxt)) and not nxt.isspace():
        return _alpha_run_len(text, i) >= 2
    # 真句末信号：到文本结尾 / 后接空白；后接小写等 → 词内点（e.g 首点 / domain）
    if not (nxt == "" or nxt.isspace() or nxt in _CLOSING):
        return False
    if _preceding_token_is_abbrev(text, i):
        return False                       # Mr. / Dr. / etc. / e.g. / i.e. / U.S.
    return True


def _alpha_run_len(text, i):
    """句点 i 前连续字母的个数。"""
    j = i - 1
    while j >= 0 and text[j].isalpha():
        j -= 1
    return i - 1 - j


def _preceding_token_is_abbrev(text, i):
    """句点 i 前是否为常见缩写：点状缩写（e.g./i.e./U.S.）或单 token（mr/dr/etc）。"""
    if i >= 2 and text[i - 1].isalpha() and text[i - 2] == ".":
        return True                        # x.y. 形态的第二个点
    j = i - 1
    while j >= 0 and text[j].isalpha():
        j -= 1
    return text[j + 1:i].lower() in _ABBREVIATIONS


def _is_cjk(ch):
    return bool(ch) and "一" <= ch <= "鿿"
