# coding: utf-8
"""
剪贴板与跨平台快捷键注入模块

提供统一的剪贴板读写与粘贴/复制/回车注入：
- macOS 优先走 pbcopy/pbpaste 避免 CoreFoundation 剪贴板线程异常，
  按键注入优先走进程内 Quartz CGEvent（毫秒级，带合成事件标记防自捕获），失败回退 osascript。
- Windows/Linux 沿用 pyclip + pynput。
"""

import asyncio
import platform
import subprocess
import sys
from contextlib import contextmanager
from typing import Optional

import pyclip
from config_client import ClientConfig as Config
from core.client.shortcut.key_mapper import MACOS_SYNTHETIC_EVENT_TAG
from . import logger

CLIPBOARD_ENCODINGS = ['utf-8', 'gbk', 'utf-16', 'latin1']


def _read_clipboard_raw() -> bytes:
    if platform.system() == 'Darwin':
        result = subprocess.run(['pbpaste'], check=True, capture_output=True, timeout=2)
        return result.stdout

    clipboard_data = pyclip.paste()
    if isinstance(clipboard_data, bytes):
        return clipboard_data
    if isinstance(clipboard_data, str):
        return clipboard_data.encode('utf-8')
    return b''


def _write_clipboard_text(content: str) -> None:
    if platform.system() == 'Darwin':
        subprocess.run(['pbcopy'], input=content.encode('utf-8'), check=True, timeout=2)
        return
    # Windows 下 pyclip.copy(bytes) 会写入 CF_RIFF 而非 CF_UNICODETEXT，必须传入 str
    pyclip.copy(content)


def safe_paste() -> str:
    """安全地从剪贴板读取并解码文本，失败返回空字符串。"""
    try:
        clipboard_data = _read_clipboard_raw()
        if not clipboard_data:
            return ""
        for encoding in CLIPBOARD_ENCODINGS:
            try:
                return clipboard_data.decode(encoding)
            except UnicodeDecodeError:
                continue
        logger.debug(f"剪贴板解码失败，尝试了编码: {CLIPBOARD_ENCODINGS}")
        return ""
    except Exception as exc:
        logger.warning(f"剪贴板读取失败: {exc}")
        return ""


def safe_copy(content: Optional[str]) -> bool:
    """安全地复制内容到剪贴板（允许空字符串以支持恢复空剪贴板）。"""
    if content is None:
        return False
    try:
        _write_clipboard_text(content)
        logger.debug(f"剪贴板写入成功，长度: {len(content)}")
        return True
    except Exception as exc:
        logger.warning(f"剪贴板写入失败: {exc}")
        return False


def copy_to_clipboard(content: str) -> bool:
    return safe_copy(content)


def _post_macos_key(keycode: int, flags: int = 0) -> bool:
    """使用 Quartz 在进程内直接发送按键事件，并写入合成标记防止被自身 tap 拦截。"""
    try:
        import Quartz

        source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        for is_down in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(source, keycode, is_down)
            if flags:
                Quartz.CGEventSetFlags(ev, flags)
            Quartz.CGEventSetIntegerValueField(
                ev, Quartz.kCGEventSourceUserData, MACOS_SYNTHETIC_EVENT_TAG
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return True
    except Exception as exc:
        logger.warning(f"Quartz 按键注入失败 (keycode={keycode:#x}): {exc}")
        return False


def _post_macos_paste() -> bool:
    import Quartz

    if hasattr(Quartz, 'CGPreflightPostEventAccess') and not Quartz.CGPreflightPostEventAccess():
        logger.warning("缺少辅助功能权限，识别结果保留在剪贴板中")
        return False
    if _post_macos_key(0x09, Quartz.kCGEventFlagMaskCommand):
        return True
    result = subprocess.run(
        ['osascript', '-e', 'tell application "System Events" to keystroke "v" using command down'],
        check=False,
        capture_output=True,
        timeout=3,
    )
    if result.returncode == 0:
        return True
    stderr = result.stderr.decode('utf-8', errors='replace').strip()
    logger.warning(
        f"自动粘贴失败（请确认已开启「辅助功能」权限，结果已保留在剪贴板中可手动 Cmd+V）: {stderr}"
    )
    return False


def post_copy_shortcut() -> bool:
    """跨平台模拟复制快捷键（macOS: Cmd+C，Windows/Linux: Ctrl+C）。"""
    if platform.system() == 'Darwin':
        import Quartz
        return _post_macos_key(0x08, Quartz.kCGEventFlagMaskCommand)
    if sys.platform == 'win32':
        import keyboard
        keyboard.press_and_release('ctrl+c')
        return True
    from pynput import keyboard as pynput_kb
    controller = pynput_kb.Controller()
    with controller.pressed(pynput_kb.Key.ctrl):
        controller.tap('c')
    return True


def post_enter_key() -> bool:
    """跨平台模拟回车键。"""
    if platform.system() == 'Darwin':
        return _post_macos_key(0x24)
    if sys.platform == 'win32':
        import keyboard
        keyboard.press_and_release('enter')
        return True
    from pynput import keyboard as pynput_kb
    pynput_kb.Controller().tap(pynput_kb.Key.enter)
    return True


@contextmanager
def save_and_restore_clipboard():
    original = safe_paste()
    try:
        yield
    finally:
        if safe_copy(original):
            logger.debug("剪贴板已恢复")


def _snapshot_macos():
    from AppKit import NSPasteboard, NSPasteboardItem

    board = NSPasteboard.generalPasteboard()
    for _ in range(2):
        version = board.changeCount()
        items = []
        for source in board.pasteboardItems() or ():
            types = list(source.types() or ())
            if not types:
                continue
            item = NSPasteboardItem.alloc().init()
            saved = 0
            for kind in types:
                data = source.dataForType_(kind)
                if data is None:
                    # Finder/Electron/富文本常附带标记型或延迟型 UTI，跳过后仍可完整恢复实际数据
                    continue
                if item.setData_forType_(data, kind):
                    saved += 1
            if saved == 0:
                raise RuntimeError(f"无法保存剪贴板类型 {types[0]}")
            items.append(item)
        if board.changeCount() == version:
            return board, items
    raise RuntimeError("剪贴板已变化")


async def paste_text(text: str, restore_clipboard: bool = True) -> bool:
    """
    写入剪贴板并模拟粘贴（macOS: Cmd+V，Windows/Linux: Ctrl+V）。

    若 macOS 粘贴注入失败（例如辅助功能未授权），不覆盖剪贴板，方便用户手动 Cmd+V。
    """
    is_macos = platform.system() == 'Darwin'
    original: Optional[str] = None
    board = None
    if restore_clipboard and is_macos:
        try:
            board, items = _snapshot_macos()
        except Exception as exc:
            logger.warning(f"无法备份剪贴板，跳过粘贴，请从菜单栏复制最近结果: {exc}")
            return False
    elif restore_clipboard:
        original = safe_paste()

    if not safe_copy(text):
        logger.warning("识别文本写入剪贴板失败，已跳过自动粘贴")
        return False

    if is_macos:
        if board is not None:
            version = board.changeCount()
            if safe_paste() != text:
                return False
        pasted = _post_macos_paste()
    else:
        from pynput import keyboard as pynput_kb
        controller = pynput_kb.Controller()
        with controller.pressed(pynput_kb.Key.ctrl):
            controller.tap('v')
        pasted = True

    if pasted and board is not None:
        await asyncio.sleep(getattr(Config, 'macos_paste_restore_delay', 0.15))
        if board.changeCount() == version:
            board.clearContents()
            if items and not board.writeObjects_(items):
                logger.warning("恢复剪贴板失败")
    elif pasted and original is not None:
        await asyncio.sleep(0.1)
        if safe_paste() == text:
            safe_copy(original)

    return pasted
