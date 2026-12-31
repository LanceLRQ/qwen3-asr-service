"""中文离线阅读稿。只从原文取区间，永不采用整句规范化输出。"""
import logging
import re
from datetime import date

from app import config as cfg

logger = logging.getLogger(__name__)
_DIGITS = "零一二三四五六七八九"
_NUMBER = str.maketrans(_DIGITS + "〇幺", "012345678901")
_CODE = re.compile(r"(验证码|订单编号|订单号)(?:是|为|：)([零〇幺一二三四五六七八九]+)"
                   r"(?=$|[。！？；]$|，(?:订单编号|订单号|验证码|每人))")
_MONEY = re.compile(r"每人([零一二两三四五六七八九十百]{1,5})(元|块钱)"
                    r"(?=$|[。！？；]$|，(?!\s*[零〇一幺二两三四五六七八九十百千万0-9]))")
_SEPARATORS = re.compile(r"^[\s，,。！？；、]+")
_DIGIT = r"[零〇幺一二两三四五六七八九0-9]"
_NUMERAL = rf"(?:{_DIGIT}|[十百千万亿])"
_CONTINUATION = re.compile(rf"{_NUMERAL}|[点A-Za-z.+-]")
# 长停顿后，年份和时长可独立成句。其余数字即使紧接正文，也可能是上一段的续读。
_NUMBER_TAIL = rf"(?!一会儿?|{_NUMERAL}+\s*(?:年|天|小时|分钟|秒)){_NUMERAL}"
_PERCENT_TAIL = re.compile(rf"[几多]|点\s*{_DIGIT}|{_NUMBER_TAIL}")
_CODE_TAIL = re.compile(rf"[A-Za-z-]|{_NUMBER_TAIL}")
_MONEY_TAIL = re.compile(rf"{_DIGIT}+\s*(?:[角毛]|分(?!钟))")


def load_itn():
    """仅显式启用时导入可选依赖，同时验证中文规则和字符映射。"""
    try:
        from wetext import Normalizer
        normalizer = Normalizer(lang="zh", operator="itn")
        if _display("百分之十二点五", "", normalizer) != "12.5%":
            raise ValueError("中文规则自检失败")
        return normalizer
    except Exception as exc:
        logger.warning("中文 ITN 未就绪，继续使用原稿 (%s)", type(exc).__name__)
        return None


def _spoken(n):
    """反向核对 0–999 的完整读法，拒绝将「一百五」猜为 150。"""
    if n < 10:
        return _DIGITS[n]
    hundreds, tens = divmod(n, 100)
    tens, units = divmod(tens, 10)
    value = _DIGITS[hundreds] + "百" if hundreds else ""
    if tens:
        value += ("" if not hundreds and tens == 1 else _DIGITS[tens]) + "十"
    elif units:
        value += "零"
    return value + (_DIGITS[units] if units else "")


def _approved(mapping):
    raw, value = mapping.input_text, mapping.output_text
    if mapping.token_type == "date" and re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", value):
        year, month, day = map(int, value.split("/"))
        try:
            date(year, month, day)
        except ValueError:
            return False
        spoken_year = "".join(_DIGITS[int(d)] for d in value[:4])
        return raw.replace("〇", "零") == f"{spoken_year}年{_spoken(month)}月{_spoken(day)}日"
    if mapping.token_type == "measure" and re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]+)?%", value):
        integer, _, fraction = value[:-1].partition(".")
        decimal = "点" + "".join(_DIGITS[int(d)] for d in fraction) if fraction else ""
        return raw == "百分之" + _spoken(int(integer)) + decimal
    return False


def _display(text, following, normalizer, *, long_pause=False):
    # 相邻段只用于否决疑似续读，不合并区间，也不跨说话人补数字。
    def continues(end, tail=None):
        suffix = _SEPARATORS.sub("", text[end:])
        adjacent = not suffix
        if adjacent:
            suffix = _SEPARATORS.sub("", following)
        if suffix.startswith("百分之"):
            return False
        if tail is not None and tail.match(suffix):
            return True
        if adjacent and long_pause:
            return False
        return _CONTINUATION.match(suffix)

    edits = []
    if "百分之" in text or ("年" in text and "月" in text and "日" in text):
        for m in normalizer.normalize_with_mapping(text).mappings:
            start, end = m.input_start, m.input_end
            if not 0 <= start < end <= len(text) or text[start:end] != m.input_text:
                raise ValueError("ITN 原文区间不匹配")
            if _approved(m) and not continues(end, _PERCENT_TAIL if m.token_type == "measure" else None):
                edits.append((start, end, m.output_text))
    for match in _CODE.finditer(text):
        sizes = (4, 6) if match[1] == "验证码" else (8,)
        if len(match[2]) in sizes and not continues(match.end(), _CODE_TAIL):
            edits.append((*match.span(2), match[2].translate(_NUMBER)))
    for match in _MONEY.finditer(text):
        if continues(match.end(), _MONEY_TAIL):
            continue
        value = normalizer.normalize(match[1])
        if re.fullmatch(r"[1-9][0-9]{1,2}", value) and _spoken(int(value)) == match[1].replace("两百", "二百"):
            edits.append((*match.span(1), value))
    last = len(text)
    for start, end, value in sorted(edits, reverse=True):
        if end > last:
            raise ValueError("ITN 区间重叠")
        text = text[:start] + value + text[end:]
        last = start
    return text


def apply_itn(result, normalizer, language, cancelled=None):
    segments = result["segments"]
    degraded = False
    for i, segment in enumerate(segments):
        if cancelled and cancelled():
            break
        text = segment["text"]
        if text.strip() in ("", "[识别失败]"):
            continue
        if normalizer is None or language != "Chinese":
            degraded = True
            break
        following = ""
        long_pause = False
        if i + 1 < len(segments):
            adjacent = segments[i + 1]
            gap = adjacent.get("start", 0) - segment.get("end", 0)
            long_pause = round(gap * 1000) >= cfg.SENTENCE_LONG_PAUSE_MS
            following = adjacent["text"]
        try:
            display = _display(text, following, normalizer, long_pause=long_pause)
        except Exception as exc:
            logger.warning("第 %d 段 ITN 处理失败 (%s)", i + 1, type(exc).__name__)
            degraded = True
            continue
        if display != text:
            segment["display_text"] = display
    if degraded and "with_itn" not in result.get("warnings", []):
        result.setdefault("warnings", []).append("with_itn")
