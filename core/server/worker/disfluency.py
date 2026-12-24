"""本地 Qwen3 听写校正器的生命周期管理、统一内存预加载与安全调用。"""
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

from . import logger
from ..state import console
from .semantic import DictationEditor, apply_guards

_AUTO_FREE_GIB = 8
_HAS_HAN = re.compile(r"[\u3400-\u9fff]")


def _macos_cpu_brand() -> str:
    try:
        res = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True, text=True, timeout=2, check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return "Apple Silicon"


def _auto_preload() -> bool:
    """在识别模型就绪后查询统一内存设备（Windows 8840U / macOS Apple Silicon）的可用内存。"""
    if sys.platform == "win32":
        try:
            import winreg
            import psutil
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
            if not re.search(r"\b8840U\b", cpu, re.I):
                return False
            memory = psutil.virtual_memory()
        except (ImportError, OSError):
            logger.info("无法检测硬件，听写校正按需加载", exc_info=True)
            return False
    elif sys.platform == "darwin" and platform.machine() == "arm64":
        try:
            import psutil
            cpu = _macos_cpu_brand()
            memory = psutil.virtual_memory()
        except (ImportError, OSError):
            logger.info("无法检测统一内存，听写校正按需加载", exc_info=True)
            return False
    else:
        return False

    free = memory.available / 2**30
    console.print(f"处理器      {cpu}\n系统内存    可用 {free:.1f} / {memory.total / 2**30:.1f} GiB", markup=False)
    return free >= _AUTO_FREE_GIB


def _load_editor(path: Path, use_gpu: bool, *, semantics: bool, repetitions: bool, format_numbers: bool) -> DictationEditor:
    from ..engines.llama import llama

    model = llama.LlamaModel(path, use_gpu=use_gpu)
    return DictationEditor(
        model,
        semantics=semantics,
        repetitions=repetitions,
        format_numbers=format_numbers,
    )


class DictationCorrector:
    """加载一份本地大语言模型权重，统一完成上下文数字规范、同音/术语纠错与口语去重。"""

    def __init__(
        self,
        path: Path,
        use_gpu: bool,
        *,
        semantics: bool = True,
        repetitions: bool = True,
        format_numbers: bool = True,
    ):
        self.path = path
        self.use_gpu = use_gpu
        self.semantics = semantics
        self.repetitions = repetitions
        self.format_numbers = format_numbers
        self._editor: DictationEditor | None = None
        self._unavailable = False
        self.last_handled_numbers = False

    @property
    def loaded(self) -> bool:
        return self._editor is not None

    def prepare(self, preload: bool | str) -> None:
        if self.loaded or self._unavailable:
            return
        if not self.path.is_file():
            self._unavailable = True
            console.print("听写校正    缺少校正模型，回退规则格式化")
            return
        if preload == "auto":
            preload = _auto_preload()
        if preload is not True:
            console.print("听写校正    待命，首次听写时加载")
            return

        console.print("听写校正    正在加载并预热模型…")
        start = time.monotonic()
        try:
            self._editor = _load_editor(
                self.path,
                self.use_gpu,
                semantics=self.semantics,
                repetitions=self.repetitions,
                format_numbers=self.format_numbers,
            )
        except Exception:
            self._unavailable = True
            logger.warning("听写校正模型加载失败，回退规则格式化", exc_info=True)
            return
        status = f"听写校正    {self._editor.model.info} · {time.monotonic() - start:.2f} 秒"
        console.print(status, markup=False)
        logger.info(status)

    def correct(self, text: str, confirm=None) -> str:
        self.last_handled_numbers = False
        if self._unavailable or not (self.semantics or self.repetitions or self.format_numbers):
            return text
        if len(text.strip()) < 2 or not _HAS_HAN.search(text):
            return text
        if not self.loaded:
            self.prepare(True)
            if not self.loaded:
                return text

        start_time = time.monotonic()
        try:
            raw = self._editor.edit(text)
            if not raw or not raw.strip() or "\n" in raw or "\r" in raw:
                return text
            result = apply_guards(
                text, raw, confirm, semantics=self.semantics,
                repetitions=self.repetitions, format_numbers=self.format_numbers,
            )
            self.last_handled_numbers = self.format_numbers
            logger.info(
                "听写校正完成，采纳修改 %s，耗时 %.0f ms",
                result != text,
                (time.monotonic() - start_time) * 1000,
            )
            return result
        except Exception:
            logger.warning("听写校正失败，本次保留原始识别结果", exc_info=True)
            return text
