"""本地 Qwen3 的中文听写校正和口语重复判断。"""
import re
import sys
import time
from pathlib import Path

from . import logger
from ..state import console
from .qwen_prompt import CachedPrompt, CONTEXT_SIZE
from .semantic import SemanticReview

_REPEAT = re.compile(r"(?P<unit>[\u3400-\u9fff]{1,4}?)(?:[，,]?[ \t]*)(?P=unit)")
_PROTECTED = re.compile(r"`[^`]*`|“[^”]*”|「[^」]*」|‘[^’]*’|'[^']*'|\"[^\"]*\"")
_SENSITIVE = frozenset("零〇一二三四五六七八九十百千万亿两幺不没无别勿")
_KEEP = frozenset("对 是 好 很 真 太 更 非常 特别 真的 谢谢 哈 呵 讨论 研究 考虑 尝试 商量".split())
_MIN_LOGIT_GAP = 2.0
_AUTO_FREE_GIB = 8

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


def _auto_preload() -> bool:
    """在识别模型就绪后查询 APU 与系统共用的可用内存。"""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        import psutil
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        if not re.search(r"\b8840U\b", cpu, re.I):
            return False
        memory = psutil.virtual_memory()
    except (ImportError, OSError):
        logger.info("无法检测硬件，口语校正按需加载", exc_info=True)
        return False
    free = memory.available / 2**30
    console.print(f"处理器      {cpu}\n系统内存    可用 {free:.1f} / {memory.total / 2**30:.1f} GiB", markup=False)
    return free >= _AUTO_FREE_GIB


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


class _QwenJudge(CachedPrompt):
    """比较两种写法在首个不同 token 处的分数。"""

    def __init__(self, path, use_gpu):
        from ..engines.llama import llama
        super().__init__(llama.LlamaModel(path, use_gpu=use_gpu), _INSTRUCTION, _EXAMPLES)

    def prefer_shorter(self, text, shorter):
        original = self.model.tokenize(text, parse_special=False)
        edited = self.model.tokenize(shorter, parse_special=False)
        eos = self.model.eos_token
        for i, (keep, drop) in enumerate(zip(original + [eos], edited + [eos])):
            if keep != drop:
                break
        else:
            return False
        tokens = original + self.suffix + original[:i]
        if len(self.prefix) + len(tokens) > CONTEXT_SIZE:
            return False
        if not self._decode(tokens if self.prefix_cached else self.prefix + tokens):
            return False
        self.prefix_cached = True
        try:
            logits = self._logits()
            return int(logits.argmax()) == drop and logits[drop] - logits[keep] >= _MIN_LOGIT_GAP
        finally:
            self._restore()


class DictationCorrector:
    """一次加载校正权重，在最终麦克风结果上分别复核语义和口语重复。"""

    def __init__(self, path: Path, use_gpu: bool, *, semantics=False, repetitions=True):
        self.semantics = semantics
        self.repetitions = repetitions
        self._semantic = None
        self.path = path
        self.use_gpu = use_gpu
        self._judge = None
        self._unavailable = False

    @property
    def loaded(self) -> bool:
        return self._judge is not None

    def prepare(self, preload: bool | str) -> None:
        if self.loaded or self._unavailable:
            return
        if not self.path.is_file():
            self._unavailable = True
            console.print("口语校正    缺少校正模型，继续听写")
            return
        if preload == "auto":
            preload = _auto_preload()
        if preload is not True:
            console.print("口语校正    待命，首次需要校正时加载")
            return

        console.print("口语校正    正在加载并预热模型…")
        start = time.monotonic()
        try:
            self._judge = _QwenJudge(self.path, self.use_gpu)
        except Exception:
            self._unavailable = True
            logger.warning("口语校正模型加载失败，继续听写", exc_info=True)
            return
        if self.semantics:
            try:
                self._semantic = SemanticReview(self._judge.model)
            except Exception:
                self.semantics = False
                logger.warning("整句语义校正加载失败，继续听写", exc_info=True)
        status = f"口语校正    {self._judge.model.info} · {time.monotonic() - start:.2f} 秒"
        console.print(status, markup=False)
        logger.info(status)

    def _review(self, text, confirm):
        result = text
        protected = [m.span() for m in _PROTECTED.finditer(text)]
        edits = self._semantic.suggest(text, allow_terms=confirm is not None)
        for start, end, word in edits:
            if any(start < b and end > a for a, b in protected):
                continue
            source = text[start:end]
            if word.isascii() and (confirm is None or _SENSITIVE.intersection(source)):
                continue
            if not word.isascii() and any(a != b and _SENSITIVE.intersection(a + b) for a, b in zip(source, word)):
                continue
            if confirm is not None and not confirm(text, start, end, word):
                continue
            result = result[:start] + word + result[end:]
        return result

    def correct(self, text: str, confirm=None) -> str:
        if self._unavailable:
            return text
        if self.semantics and len(text) >= 4 and re.search(r"[\u3400-\u9fff]", text):
            if not self.loaded:
                self.prepare(True)
            if self._semantic is not None:
                start_time = time.monotonic()
                try:
                    reviewed = self._review(text, confirm)
                    logger.info("整句语义校正完成，采纳修改 %s，耗时 %.0f ms", reviewed != text,
                                (time.monotonic() - start_time) * 1000)
                    text = reviewed
                except Exception:
                    logger.warning("整句语义校正失败，保留原文", exc_info=True)
        if not self.repetitions or self._unavailable:
            return text
        spans = list(_candidates(text))
        if not spans or len(spans) > 4:
            return text
        if not self.loaded:
            self.prepare(True)
            if not self.loaded:
                return text
        try:
            start_time = time.monotonic()
            result = text
            for start, end in reversed(spans):
                shorter = result[:start] + result[end:]
                if self._judge.prefer_shorter(result, shorter):
                    result = shorter
            logger.info("口语校正完成，%d 处候选，耗时 %.0f ms", len(spans), (time.monotonic() - start_time) * 1000)
            return result
        except Exception:
            self._unavailable = True
            self._judge = None
            self._semantic = None
            logger.warning("口语校正不可用，本次运行保留原始听写结果", exc_info=True)
            return text
