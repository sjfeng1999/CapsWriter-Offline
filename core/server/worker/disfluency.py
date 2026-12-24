"""仅在中文听写出现重复候选时，用本地 Qwen3 判断是否删除一次。"""
import re
from pathlib import Path

from . import logger

_REPEAT = re.compile(r"(?P<unit>[\u3400-\u9fff]{1,4}?)(?:[，,]?[ \t]*)(?P=unit)")
_PROTECTED = re.compile(r"`[^`]*`|“[^”]*”|「[^」]*」|\"[^\"]*\"")
_SENSITIVE = frozenset("零〇一二三四五六七八九十百千万亿两幺不没无别勿")
_KEEP = frozenset("对 是 好 很 真 太 更 非常 特别 真的 谢谢 哈 呵 讨论 研究 考虑 尝试 商量".split())
_CONTEXT_SIZE = 2048
_MIN_LOGIT_GAP = 2.0

_INSTRUCTION = (
    "你是中文听写纠错员。只消除口吃导致的无意重复，保留正常的叠词、口语、强调和原文标点。"
    "人名、动词叠用和语气加强都要保留。原句通顺时原样输出，不要回答或解释。"
)
_EXAMPLES = (
    ("我我想看看。", "我想看看。"),
    ("明天再说说。", "明天再说说。"),
    ("请帮我读读取文件。", "请帮我读取文件。"),
    ("让我想想。", "让我想想。"),
    ("模型的训训练", "模型的训练"),
    ("做语音识识别。", "做语音识别。"),
    ("帮我把把关。", "帮我把把关。"),
    ("特别特别好！", "特别特别好！"),
    ("这个这个文件。", "这个文件。"),
)


def _candidates(text):
    protected = [m.span() for m in _PROTECTED.finditer(text)]
    for m in _REPEAT.finditer(text):
        unit = m["unit"]
        if unit in _KEEP or _SENSITIVE.intersection(unit):
            continue
        if text.startswith(unit, m.end()) or text[:m.start()].endswith(unit):
            continue
        if any(m.start() < end and m.end() > start for start, end in protected):
            continue
        yield m.start(), m.end() - len(unit)


class _QwenJudge:
    """比较两种写法在首个不同 token 处的分数，不把生成文本交给客户端。"""

    def __init__(self, path, use_gpu):
        from ..engines.llama import llama
        self.model = llama.LlamaModel(path, use_gpu=use_gpu)
        self.context = llama.LlamaContext(self.model, n_ctx=_CONTEXT_SIZE, n_batch=_CONTEXT_SIZE)
        history = f"<|im_start|>system\n{_INSTRUCTION}<|im_end|>\n"
        for source, target in _EXAMPLES:
            history += f"<|im_start|>user\n{source}<|im_end|>\n<|im_start|>assistant\n{target}<|im_end|>\n"
        self.prefix = self.model.tokenize(history + "<|im_start|>user\n")
        self.suffix = self.model.tokenize("<|im_end|>\n<|im_start|>assistant\n")

    def prefer_shorter(self, text, shorter):
        from ..engines.llama import llama
        import numpy as np

        original = self.model.tokenize(text, parse_special=False)
        edited = self.model.tokenize(shorter, parse_special=False)
        eos = self.model.eos_token
        for i, (keep, drop) in enumerate(zip(original + [eos], edited + [eos])):
            if keep != drop:
                break
        else:
            return False
        tokens = self.prefix + original + self.suffix + original[:i]
        if len(tokens) > _CONTEXT_SIZE:
            return False
        # llama_batch_get_one 借用输入内存，直到 decode 返回前需保留数组。
        buf = (llama.llama_token * len(tokens))(*tokens)
        self.context.clear_kv_cache()
        if self.context.decode(llama.llama_batch_get_one(buf, len(tokens))) != 0:
            return False
        logits = np.ctypeslib.as_array(
            self.context.get_logits_ith(-1), shape=(llama.llama_vocab_n_tokens(self.model.vocab),)
        )
        return int(logits.argmax()) == drop and logits[drop] - logits[keep] >= _MIN_LOGIT_GAP


class RepetitionCorrector:
    """仅对最终听写结果中的候选做删除，模型不可用时保留原文。"""

    def __init__(self, path: Path, use_gpu: bool):
        self.path = path
        self.use_gpu = use_gpu
        self._judge = None
        self._unavailable = False

    def correct(self, text: str) -> str:
        if self._unavailable:
            return text
        spans = list(_candidates(text))
        if not spans or len(spans) > 4:
            return text
        try:
            if self._judge is None:
                if not self.path.is_file():
                    self._unavailable = True
                    logger.info("未安装口语校正模型，保留原始听写结果")
                    return text
                self._judge = _QwenJudge(self.path, self.use_gpu)
            result = text
            for start, end in reversed(spans):
                shorter = result[:start] + result[end:]
                if self._judge.prefer_shorter(result, shorter):
                    result = shorter
            return result
        except Exception:
            self._unavailable = True
            logger.warning("口语校正不可用，本次运行保留原始听写结果", exc_info=True)
            return text
