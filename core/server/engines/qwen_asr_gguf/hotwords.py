"""对 Qwen 的热词复核结果做原句位置校验。"""
import re
from collections import defaultdict
from pathlib import Path

from core.hotword.hot_phoneme import MatchResult, PhonemeCorrector
from core.tools.chinese_itn import chinese_to_num


class HotwordIndex:
    """按词表文件版本复用音素索引。"""

    def __init__(self, path: Path):
        self.path = path
        self._version = None
        self._corrector = None

    def candidates(self, text: str, threshold: float) -> list[MatchResult]:
        try:
            info = self.path.stat()
        except FileNotFoundError:
            self._version = None
            self._corrector = None
            return []
        version = info.st_mtime_ns, info.st_size, threshold
        if self._version != version:
            corrector = PhonemeCorrector(threshold=threshold)
            corrector.update_hotwords(self.path.read_text(encoding="utf-8-sig"))
            self._corrector = corrector
            self._version = version
        return self._corrector.candidates(text)

    def allows(self, text: str, match: MatchResult) -> bool:
        index = self._corrector
        if index is None:
            return True
        if text[match.start:match.end] in index.hotwords:
            return False
        if not index.blacklists.get(match.hotword):
            return True
        return not index._is_blacklisted(text, match, index._tokenize_semantic_words(text), 5)


def confirm_edit(text, start, end, word, segment, index, review):
    """中文同音词遵守词表排除项。跨语言候选还须与本段录音复核结果一致。"""
    match = MatchResult(start, end, 1.0, word)
    if not index.allows(text, match):
        return False
    if not word.isascii():
        return True
    # 长听写按片段解码，末段音频不能用于核实前一段的词。
    segment = " ".join(segment.replace("@@", "").split())
    if not segment.endswith(text[start:]):
        return False
    relative = len(segment) - len(text) + start
    candidate = match._replace(start=relative, end=relative + end - start)
    hint = word
    if not text[start:end].isascii():
        before = re.search(r"[\u3400-\u9fff]$", segment[:relative].rstrip())
        after = re.match(r"[\u3400-\u9fff]{1,2}", text[end:].lstrip())
        hint = (before.group() if before else "") + word + (after.group() if after else "")
    return confirmed_text(segment, review(hint), [candidate]) != segment


def confirmed_text(original: str, reviewed: str, candidates: list[MatchResult]) -> str:
    """仅接受原位置的原词或候选词，其余文字必须匹配。"""
    if not reviewed or original == reviewed:
        return original

    choices = defaultdict(list)
    for m in candidates:
        choices[m.start, m.end].append(m.hotword)

    def compact(s):
        return "".join(chinese_to_num(s).split())

    # 两轮可能分别写成“403 路”和“四零三路”。仅在比较时归一化，输出保留原句。
    pattern = []
    replacements = []
    cursor = 0
    for (start, end), words in sorted(choices.items()):
        pattern.append(re.escape(compact(original[cursor:start])))
        options = {compact(word): word for word in words}
        options[compact(original[start:end])] = original[start:end]
        pattern.append("(" + "|".join(map(re.escape, options)) + ")")
        replacements.append((start, end, options))
        cursor = end
    pattern.append(re.escape(compact(original[cursor:])))
    match = re.fullmatch("".join(pattern), compact(reviewed))
    if not match:
        return original

    result = original
    for (start, end, options), word in reversed(list(zip(replacements, match.groups()))):
        result = result[:start] + options[word] + result[end:]
    return result
