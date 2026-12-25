"""仅从整句候选中采纳能单独验证的局部修改。"""
import difflib
import re

from pypinyin import lazy_pinyin

from core.tools.chinese_itn.mappings import num_mapper, value_mapper

_QUOTED = r'''`[^`]*`|“[^”]*”|「[^」]*」|‘[^’]*’|'[^']*'|"[^"]*"'''
_DIGITS = {**num_mapper, "〇": "0"}
_INTEGER = r"[0-9零〇一二两三四五六七八九十百千万亿幺]+"
_CLOCK = rf"({_INTEGER})点(一刻|三刻|半|{_INTEGER}分)"
_SCALAR = rf"{_INTEGER}(?:[.点]{_INTEGER})*"
_FRACTION = rf"{_INTEGER}分之{_INTEGER}|[0-9]+/[0-9]+"
_NUMBER = rf"(?:零下|[+正负-])?(?:{_CLOCK}|{_FRACTION}|(?:百分之|千分之)?{_SCALAR}(?:比{_SCALAR}|:{_SCALAR}|[%‰])?)"
_IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9]*(?:[.-][A-Za-z_0-9]+)*(?:\+\+|#)?"
_ATOM = re.compile(rf"{_QUOTED}|{_IDENTIFIER}|{_NUMBER}|.", re.S)
_HAN = re.compile(r"[\u3400-\u9fff]+")
_SENSITIVE = frozenset("不没无别勿莫非否未难禁止正负是对错有能可要加减增降买卖开关启弃停删保留允拒反上下左右进退前后高低大小少多") | set(value_mapper)
_EMPHASIS = frozenset("好 很 真 太 更 非常 特别 真的 谢谢 哈 呵 讨论 研究 考虑 尝试 商量 一定 千万 绝对 极其".split())
_LOGIC_WORDS = frozenset("not no never false true on off and or without enable disable".split())
_REDUPLICATION = frozenset("看想说试问听等走聊读写学帮把算查找做谈玩笑慢快大小明刚常爸妈爷奶姐哥弟妹")


def _integer(text):
    """保留逐位读出的前导零，只解释量级、位次明确的中文整数（含 20万/5亿 这类混合写法）。"""
    if text.isascii():
        return text
    mixed = re.fullmatch(r"([0-9]+)([万亿])", text)
    if mixed:
        num, unit = mixed.groups()
        return str(int(num) * value_mapper[unit])
    if not re.search("[十百千万亿]", text):
        return "".join(_DIGITS.get(c, c) for c in text)
    total = group = 0
    previous_group, previous_unit = 10**12, 10000
    digit = None
    zero = False
    for i, ch in enumerate(text):
        value = value_mapper.get(ch, 0 if ch == "〇" else None)
        if value is None:
            return None
        if value < 10:
            if digit is not None:
                return None
            if value:
                digit = value
            else:
                zero = True
        elif value < 10000:
            if i == 0 and value == 10:
                digit = 1
            if digit is None or value >= previous_unit:
                return None
            group += digit * value
            previous_unit = value
            digit, zero = None, False
        else:
            group += digit or 0
            if not group or value >= previous_group:
                return None
            total += group * value
            previous_group, group, previous_unit = value, 0, 10000
            digit, zero = None, False
    # “一万二”、“三百五”等口语省略有歧义，保留原文。
    if digit and not zero and previous_unit > 10:
        return None
    return str(total + group + (digit or 0))


def _canonical_number(token):
    if not re.fullmatch(_NUMBER, token):
        return None
    if token.startswith("零下"):
        sign, body = "-", token[2:]
    else:
        sign = {"负": "-", "正": "+", "+": "+", "-": "-"}.get(token[0], "")
        body = token[1:] if sign else token
    if not body:
        return None
    clock = re.fullmatch(_CLOCK, body)
    if clock:
        hour, minute = clock.groups()
        minute = {"半": "30", "一刻": "15", "三刻": "45"}.get(minute, minute.removesuffix("分"))
        hh, mm = _integer(hour), _integer(minute)
        return sign + hh + ":" + mm.zfill(2) if hh and mm else None
    if "分之" in body and not body.startswith(("百分之", "千分之")):
        denom, numer = body.split("分之", 1)
        d, n = _integer(denom), _integer(numer)
        return f"{sign}{n}/{d}" if d and n else None
    if "/" in body:
        numer, denom = body.split("/", 1)
        n, d = _integer(numer), _integer(denom)
        return f"{sign}{n}/{d}" if d and n else None

    for prefix, unit in (("百分之", "%"), ("千分之", "‰")):
        if body.startswith(prefix):
            body = body[len(prefix):] + unit
    suffix = body[-1] if body[-1] in "%‰" else ""
    parts = re.split(r"([.点比:])", body.removesuffix(suffix))
    for i, part in enumerate(parts):
        if i % 2:
            parts[i] = "." if part in ".点" else ":"
        else:
            parts[i] = _integer(part)
            if not parts[i]:
                return None
    return sign + "".join(parts) + suffix


def _clock_equivalent(src, dst):
    """支持无「分」字口语时刻到 HH:MM 的等值校验（如 十点二十 -> 10:20），排除 三点一四 这类逐位小数。"""
    m_src = re.fullmatch(rf"({_INTEGER})点({_INTEGER})", src)
    m_dst = re.fullmatch(r"([0-9]{1,2}):([0-9]{2})", dst)
    if not m_src or not m_dst:
        return False
    raw_min = m_src.group(2)
    if not raw_min.isascii() and len(raw_min) >= 2 and "十" not in raw_min and not raw_min.startswith(("零", "〇")):
        return False
    sh, sm = _integer(m_src.group(1)), _integer(raw_min)
    if not sh or not sm:
        return False
    ih, im = int(sh), int(sm)
    return 0 <= ih <= 24 and 0 <= im <= 59 and ih == int(m_dst.group(1)) and im == int(m_dst.group(2))


def _stutter(text, start, end):
    fragment = text[start:end].strip("，, ")
    if not 1 <= len(fragment) <= 8 or not _HAN.fullmatch(fragment):
        return False
    # 支持连续三次以上卡壳（如“我我我想看看”删除“我我”，提取基元“我”）
    unit = fragment
    for size in range(1, min(4, len(fragment) // 2) + 1):
        if len(fragment) % size == 0 and fragment[:size] * (len(fragment) // size) == fragment:
            unit = fragment[:size]
            break
    if not 1 <= len(unit) <= 4:
        return False
    if unit in _EMPHASIS or _SENSITIVE.intersection(unit):
        return False
    left, right = text[:start].rstrip("，, "), text[end:].lstrip("，, ")
    if not (left.endswith(unit) or right.startswith(unit)):
        return False
    if len(unit) == 1 and unit in _REDUPLICATION:
        # “读读取”允许去掉一次，“读读”保留。
        tail = right.removeprefix(unit) if not left.endswith(unit) else right
        return (unit + tail[:1]) in {"读取", "写入", "查看", "查找", "学习"}
    return True


def _can_review_term(src, dst, prefix):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,23}|[A-Za-z](?:\+\+|#)", dst):
        return False
    if src.lower() in _LOGIC_WORDS or dst.lower() in _LOGIC_WORDS:
        return False
    if re.search(r"[0-9零〇一二两三四五六七八九十百千万亿幺_./@:#-]\s*$", prefix):
        return False
    return bool(re.fullmatch(r"[a-z]{2,24}", src) or (2 <= len(src) <= 7 and _HAN.fullmatch(src)))


def _atoms(text):
    matches = list(_ATOM.finditer(text))
    return [m.group() for m in matches], [m.start() for m in matches] + [len(text)]


def apply_guards(original, edited, confirm=None, *, semantics=True, repetitions=True, format_numbers=True):
    edited = edited.strip()
    if not edited or edited == original or "\n" in edited or "\r" in edited:
        return original
    if len(edited) > len(original) + max(12, len(original) // 3):
        return original

    before, offsets = _atoms(original)
    after, _ = _atoms(edited)
    result = []
    term_checks = 0
    corrections = 0
    for tag, i, j, a, b in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        start, end = offsets[i], offsets[j]
        src, dst = original[start:end], "".join(after[a:b])
        if tag == "delete" and repetitions and _stutter(original, start, end):
            continue
        if tag != "replace":
            result.append(src)
            continue

        replacement = src
        number = _canonical_number(src) if format_numbers else None
        if number is not None:
            if re.search("[0-9]", dst) and (number == _canonical_number(dst) or _clock_equivalent(src, dst)):
                replacement = dst
        elif semantics and not _SENSITIVE.intersection(src + dst):
            if (len(src) == len(dst) == 1 and _HAN.fullmatch(src + dst)
                    and not set(src + dst).intersection('得的地他她它再在')
                    and lazy_pinyin(src) == lazy_pinyin(dst)):
                if confirm is None or confirm(original, start, end, dst):
                    replacement = dst
            elif term_checks < 2 and confirm is not None and _can_review_term(src, dst, original[:start]):
                term_checks += 1
                if confirm(original, start, end, dst):
                    replacement = dst
            corrections += replacement != src
        result.append(replacement)
    return "".join(result) if corrections <= 3 else original
