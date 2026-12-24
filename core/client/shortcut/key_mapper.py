# coding: utf-8
"""
按键映射相关

处理按键名称和虚拟键码之间的转换，以及相关常量定义
"""

import sys
from pynput import keyboard
from . import logger

if sys.platform == 'win32':
    from pynput._util.win32 import KeyTranslator
    _key_translator = KeyTranslator()
else:
    _key_translator = None

# 特殊键 VK 映射（从 pynput 复制）
_SPECIAL_KEYS = {
    key.value.vk: key
    for key in keyboard.Key
    if getattr(key.value, 'vk', None) is not None
}

# macOS Quartz 虚拟键码与修饰标志映射
# (keycode_set, generic_flag_mask, device_side_flag_mask)
MACOS_MODIFIER_KEYS = {
    'fn':        ((0x3F, 0xB3), 0x00800000, 0),       # kVK_Function / Globe, kCGEventFlagMaskSecondaryFn
    'cmd':       ((0x37,),      0x00100000, 0x0008),  # kVK_Command, NX_DEVICELCMDKEYMASK
    'cmd_l':     ((0x37,),      0x00100000, 0x0008),
    'cmd_r':     ((0x36,),      0x00100000, 0x0010),  # kVK_RightCommand, NX_DEVICERCMDKEYMASK
    'shift':     ((0x38,),      0x00020000, 0x0002),  # kVK_Shift, NX_DEVICELSHIFTKEYMASK
    'shift_l':   ((0x38,),      0x00020000, 0x0002),
    'shift_r':   ((0x3C,),      0x00020000, 0x0004),  # kVK_RightShift, NX_DEVICERSHIFTKEYMASK
    'alt':       ((0x3A,),      0x00080000, 0x0020),  # kVK_Option, NX_DEVICELALTKEYMASK
    'alt_l':     ((0x3A,),      0x00080000, 0x0020),
    'alt_r':     ((0x3D,),      0x00080000, 0x0040),  # kVK_RightOption, NX_DEVICERALTKEYMASK
    'alt_gr':    ((0x3D,),      0x00080000, 0x0040),
    'ctrl':      ((0x3B,),      0x00040000, 0x0001),  # kVK_Control, NX_DEVICELCTLKEYMASK
    'ctrl_l':    ((0x3B,),      0x00040000, 0x0001),
    'ctrl_r':    ((0x3E,),      0x00040000, 0x2000),  # kVK_RightControl, NX_DEVICERCTLKEYMASK
    'caps_lock': ((0x39,),      0x00010000, 0),       # kVK_CapsLock, kCGEventFlagMaskAlphaShift
}

# macOS 普通键 Quartz 虚拟键码 -> 标准键名
MACOS_KEYCODE_TO_NAME = {
    0x00: 'a', 0x0B: 'b', 0x08: 'c', 0x02: 'd', 0x0E: 'e', 0x03: 'f',
    0x05: 'g', 0x04: 'h', 0x22: 'i', 0x26: 'j', 0x28: 'k', 0x25: 'l',
    0x2E: 'm', 0x2D: 'n', 0x1F: 'o', 0x23: 'p', 0x0C: 'q', 0x0F: 'r',
    0x01: 's', 0x11: 't', 0x20: 'u', 0x09: 'v', 0x0D: 'w', 0x07: 'x',
    0x10: 'y', 0x06: 'z',
    0x1D: '0', 0x12: '1', 0x13: '2', 0x14: '3', 0x15: '4',
    0x17: '5', 0x16: '6', 0x1A: '7', 0x1C: '8', 0x19: '9',
    0x24: 'enter', 0x30: 'tab', 0x31: 'space', 0x33: 'backspace',
    0x35: 'esc', 0x75: 'delete', 0x73: 'home', 0x77: 'end',
    0x74: 'page_up', 0x79: 'page_down',
    0x7B: 'left', 0x7C: 'right', 0x7D: 'down', 0x7E: 'up',
    0x7A: 'f1',  0x78: 'f2',  0x63: 'f3',  0x76: 'f4',
    0x60: 'f5',  0x61: 'f6',  0x62: 'f7',  0x64: 'f8',
    0x65: 'f9',  0x6D: 'f10', 0x67: 'f11', 0x6F: 'f12',
    0x69: 'f13', 0x6B: 'f14', 0x71: 'f15', 0x6A: 'f16',
    0x40: 'f17', 0x4F: 'f18', 0x50: 'f19', 0x5A: 'f20',
}
MACOS_NAME_TO_KEYCODE = {name: code for code, name in MACOS_KEYCODE_TO_NAME.items()}
MACOS_MOUSE_BUTTON_MAP = {3: 'x1', 4: 'x2'}
MACOS_SYNTHETIC_EVENT_TAG = 0x43575254  # 'CWRT'，用于识别本进程补发的合成事件

# 小键盘按键映射（VK -> 名称）
NUMPAD_KEYS = {
    0x60: 'numpad0',  0x61: 'numpad1',  0x62: 'numpad2',  0x63: 'numpad3',
    0x64: 'numpad4',  0x65: 'numpad5',  0x66: 'numpad6',  0x67: 'numpad7',
    0x68: 'numpad8',  0x69: 'numpad9',
    0x6A: 'numpad_multiply',  # *
    0x6B: 'numpad_add',       # +
    0x6C: 'numpad_separator', # （通常未使用）
    0x6D: 'numpad_subtract',  # -
    0x6E: 'numpad_decimal',   # 小数点
    0x6F: 'numpad_divide',    # /
}

# Windows 键盘消息常量
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

# Windows 鼠标消息常量
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
XBUTTON1 = 0x0001
XBUTTON2 = 0x0002

# 按键消息集合
KEYBOARD_MESSAGES = (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP)
KEY_UP_MESSAGES = (WM_KEYUP, WM_SYSKEYUP)
KEY_DOWN_MESSAGES = (WM_KEYDOWN, WM_SYSKEYDOWN)
MOUSE_MESSAGES = (WM_XBUTTONDOWN, WM_XBUTTONUP)

# 可恢复的切换键（需要录音完成后恢复状态的锁键）
RESTORABLE_KEYS = {
    'caps_lock',    # 大写锁定
    'num_lock',     # 数字键盘锁定
    'scroll_lock',  # 滚动锁定
}


class KeyMapper:
    """按键映射器"""

    # pynput 特殊键对象缓存
    _SPECIAL_KEY_OBJECTS = None

    @classmethod
    def _get_special_key_objects(cls):
        """获取 pynput 特殊键对象（延迟初始化）"""
        if cls._SPECIAL_KEY_OBJECTS is None:
            # 直接从 pynput keyboard.Key 枚举构建 name -> key 映射，
            # 覆盖全部特殊键（含 insert/home/end/方向键/page_up 等），避免手工枚举遗漏
            cls._SPECIAL_KEY_OBJECTS = {
                key.name: key
                for key in keyboard.Key
            }
        return cls._SPECIAL_KEY_OBJECTS

    @staticmethod
    def vk_to_name(vk: int) -> str:
        """
        将虚拟键码转换为按键名称

        Args:
            vk: 虚拟键码

        Returns:
            str: 按键名称（与 Shortcut.key 格式一致）
        """
        # 首先检查是否是特殊键（pynput Key 枚举）
        if vk in _SPECIAL_KEYS:
            return _SPECIAL_KEYS[vk].name

        # 检查是否是小键盘按键
        if vk in NUMPAD_KEYS:
            return NUMPAD_KEYS[vk]

        # 使用 pynput 的 KeyTranslator 获取字符（字母、数字、符号键）
        try:
            params = _key_translator(vk, is_press=True)
            if 'char' in params and params['char'] is not None:
                return params['char']
        except Exception:
            pass

        # 未知键码，返回 vk_ 格式
        return f'vk_{vk}'

    @staticmethod
    def name_to_key(key_name: str):
        """
        将按键名称转换为 pynput 按键对象

        Args:
            key_name: 按键名称

        Returns:
            pynput 按键对象或 None
        """
        # 特殊按键
        special_keys = KeyMapper._get_special_key_objects()
        if key_name in special_keys:
            return special_keys[key_name]

        # 单个字符按键
        if len(key_name) == 1:
            return keyboard.KeyCode.from_char(key_name)

        logger.warning(f"未知按键名称: {key_name}")
        return None
