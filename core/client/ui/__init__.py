# coding: utf-8
"""
客户端 UI 门面模块

该模块作为客户端访问 UI 功能的统一入口。
在导入此模块时，会自动将客户端的 logger 注入到通用 UI 模块中。
并重新导出常用的 UI 组件。
"""

from .. import logger
import core.ui

# 1. 注入 Client Logger 到通用 UI 模块
core.ui.set_ui_logger(logger)

# 2. 导出客户端特有的 UI 组件
from core.client.ui.tips import TipsDisplay

# 3. 重新导出通用 UI 组件 (Re-export)
# 这样客户端其他模块只需 from core.client.ui import ... 即可
from core.ui import (
    toast,
    toast_stream,
    ToastMessage,
    ToastMessageManager,
    enable_min_to_tray,
    stop_tray,
)

# 4. 导出菜单处理器（tkinter 不可用时延迟降级，避免阻断客户端启动）
try:
    from core.ui.hotword_menu_handler import on_add_hotword
    from core.ui.context_menu_handler import on_edit_context
except ImportError:
    def on_add_hotword():
        logger.warning("当前 Python 环境未安装 tkinter，请直接编辑 hot.txt")

    def on_edit_context():
        logger.warning("当前 Python 环境未安装 tkinter，请直接编辑 config_client.py")

__all__ = [
    'logger',
    'TipsDisplay',
    'toast',
    'toast_stream',
    'ToastMessage',
    'ToastMessageManager',
    'enable_min_to_tray',
    'stop_tray',
    'on_add_hotword',
    'on_edit_context',
]
