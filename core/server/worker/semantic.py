"""基于整句听写的局部同音纠错和跨语言候选发现。"""
import re

from pypinyin import lazy_pinyin

from .qwen_prompt import CachedPrompt, CONTEXT_SIZE

_INSTRUCTION = (
    "你是中文语音识别纠错专家。根据整句语义纠正同音错字、发音相近的误听，"
    "特别是中英混说时听成中文的英文技术术语，例如 Python、CUDA、PyTorch、Git。"
    "只纠正明显的识别错误，日常中文通顺则原样保留。不得润色、改写、回答问题、"
    "改标点、改数字或消除重复。直接输出纠错后的原句。"
)
_EXAMPLES = (
    ("帮我写一个拍森脚本。", "帮我写一个Python脚本。"),
    ("这个很酷的功能好用吗？", "这个很酷的功能好用吗？"),
    ("刚刚说完。", "刚刚说完。"),
    ("公司的会意室在哪？", "公司的会议室在哪？"),
    ("再想想。", "再想想。"),
    ("这个寄存气不能用。", "这个寄存器不能用。"),
    ("英伟达的酷的工具包。", "英伟达的CUDA工具包。"),
    ("今天的天气很热。", "今天的天气很热。"),
    ("帮我看看这个布丁的代码。", "帮我看看这个补丁的代码。"),
    ("这是今天做好的布丁。", "这是今天做好的布丁。"),
)
_HAN = re.compile(r"[\u3400-\u9fff]+")
_MIN_GAP = 6.0
_MAX_OUTPUTS = 128


def _homophone(text, start, word):
    source = text[start:start + len(word)]
    if not _HAN.fullmatch(source) or len(source) != len(word):
        return False
    changes = [(a, b) for a, b in zip(source, word) if a != b]
    if len(changes) != 1 or set(changes[0]).intersection("的地得他她它再在"):
        return False
    return lazy_pinyin(source) == lazy_pinyin(word)


def _term_span(text, start, continuation):
    """用模型重新接回原文的位置确定术语边界，不采纳后续生成的文字。"""
    match = re.fullmatch(r"([A-Za-z]{2,24})\s*([^A-Za-z\s].*)", continuation.strip())
    if not match:
        return None
    word, suffix = match.groups()
    if re.search(r"[a-zA-Z0-9_./@:#-]$", text[:start]):
        return None
    tail = text[start:]
    # “酷的加速”可能被续写成“CUDA 的加速”。边界由后文确定，是否去掉“的”交给录音复核。
    if suffix.startswith("的") and tail[1:2] == "的":
        suffix = suffix[1:]
    for source_length in range(2, min(7, len(tail)) + 1):
        source = tail[:source_length]
        if not _HAN.fullmatch(source) and not re.fullmatch("[a-z]+", source):
            continue
        if re.match(r"[a-zA-Z0-9_/@:#-]|\.[a-zA-Z]", tail[source_length:]):
            continue
        if not suffix or source.lower() == word.lower() or not tail[source_length:].lstrip().startswith(suffix):
            continue
        return start, start + source_length, word
    return None


class SemanticReview(CachedPrompt):
    def __init__(self, model):
        super().__init__(model, _INSTRUCTION, _EXAMPLES)

    def _differences(self, original):
        # 原句既是用户输入，又是待评分的回答。分批取分数，限制长句的词表缓冲区。
        prompt = original + self.suffix[:-1]
        if not self.prefix_cached:
            prompt = self.prefix + prompt
        answer = self.suffix[-1:] + original[:-1]
        for offset in range(0, len(answer), _MAX_OUTPUTS):
            chunk = answer[offset:offset + _MAX_OUTPUTS]
            if not self._decode(prompt + chunk, len(chunk)):
                raise RuntimeError("整句评分失败")
            self.prefix_cached = True
            prompt = []
            for j in range(len(chunk)):
                logits = self._logits(j - len(chunk))
                predicted = int(logits.argmax())
                gap = float(logits[predicted] - logits[original[offset + j]])
                if gap >= _MIN_GAP:
                    yield offset + j, predicted, gap

    def _complete_term(self, text, start, position, token):
        if not self.context.keep_prefix(position):
            self.prefix_cached = False
            return None
        tokens = [token]
        for _ in range(5):
            if not self._decode([tokens[-1]]):
                return None
            token = int(self._logits().argmax())
            if token == self.model.eos_token:
                break
            tokens.append(token)
            continuation = self.model.detokenize(tokens)
            if not re.fullmatch(r"[A-Za-z]+\s*的?", continuation.strip()):
                return _term_span(text, start, continuation)
        return None

    def suggest(self, text, allow_terms):
        original = self.model.tokenize(text, parse_special=False)
        answer_start = len(self.prefix) + len(original) + len(self.suffix)
        if not original or answer_start + len(original) + 5 > CONTEXT_SIZE:
            return []
        edits = []
        try:
            differences = sorted(self._differences(original), key=lambda item: -item[2])
            for i, token, _ in differences:
                prefix = self.model.detokenize(original[:i])
                if not text.startswith(prefix):
                    continue
                start = len(prefix)
                while start < len(text) and text[start].isspace():
                    start += 1
                word = self.model.token_to_piece(token).strip()
                if _HAN.fullmatch(word) and _homophone(text, start, word):
                    edit = start, start + len(word), word
                elif allow_terms and re.fullmatch("[a-zA-Z]+", word) and not text.startswith(word, start):
                    edit = self._complete_term(text, start, answer_start + i, token)
                    allow_terms = False
                else:
                    continue
                if edit and all(edit[1] <= a or edit[0] >= b for a, b, _ in edits):
                    edits.append(edit)
            return sorted(edits, reverse=True) if len(edits) <= 3 else []
        finally:
            self._restore()
