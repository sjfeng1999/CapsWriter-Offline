# coding: utf-8
"""
macOS Quartz CGEventTap 全局快捷键监听器。

工程保障：
- 仅在辅助功能就绪后创建主动 CGEventTap（规避 AX 与 IM 并发请求冲突）；
- 启动后通过打标合成 ping 探针验证回调真实存活，识破 ad-hoc 重签导致的 stale 死 tap；
- 回调内只做 O(1) 状态判定并转发到单线程执行器，绝不阻塞系统事件管道；
- 对 DisabledByTimeout 施加时间窗预算，对 DisabledByUserInput / 掉权及时降级上报。
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Set, Tuple

from . import logger
from .key_mapper import (
    MACOS_KEYCODE_TO_NAME,
    MACOS_MODIFIER_KEYS,
    MACOS_MOUSE_BUTTON_MAP,
    MACOS_SYNTHETIC_EVENT_TAG,
)

# 启动活体探针：使用极少被占用的 F17 (0x40) + 独立标记，回调收到后吞掉不透传前台应用
_PING_KEYCODE = 0x40
_PING_EVENT_TAG = 0x43575047  # 'CWPG'
_PING_ATTEMPTS = 4
_PING_INTERVAL_S = 0.25
_TIMEOUT_WINDOW_S = 5.0
_TIMEOUT_MAX_IN_WINDOW = 3


class MacOSKeyStateMachine:
    """macOS 按键与修饰键状态机（纯逻辑，无 Quartz 依赖）。"""

    def __init__(self, watched_keys: Dict[str, bool]):
        self.watched_keys = dict(watched_keys)
        self._watched_modifiers: Dict[int, List[Tuple[str, int, int]]] = {}
        self._all_modifier_keycodes: Set[int] = set()
        for name, (codes, mask, side_mask) in MACOS_MODIFIER_KEYS.items():
            for code in codes:
                self._all_modifier_keycodes.add(code)
            if name in self.watched_keys:
                for code in codes:
                    self._watched_modifiers.setdefault(code, []).append((name, mask, side_mask))

        self._active_modifiers: Set[str] = set()
        self._cancelled_modifiers: Set[str] = set()
        self._active_regular_keys: Set[str] = set()

    @staticmethod
    def _is_modifier_down(flags: int, generic_mask: int, side_mask: int) -> bool:
        if not (flags & generic_mask):
            return False
        if side_mask and (flags & 0xFFFF):
            return bool(flags & side_mask)
        return True

    def _cancel_active_modifiers(self) -> List[Tuple[str, str]]:
        """当按住 Fn 或其他修饰键期间又按下其他键时，取消本次录音以保留原有组合键。"""
        actions: List[Tuple[str, str]] = []
        for mod_name in list(self._active_modifiers):
            if mod_name == 'caps_lock':
                continue
            if mod_name not in self._cancelled_modifiers:
                self._cancelled_modifiers.add(mod_name)
                actions.append(('cancel', mod_name))
        return actions

    def on_flags_changed(self, keycode: int, flags: int) -> List[Tuple[str, str]]:
        actions: List[Tuple[str, str]] = []
        entries = self._watched_modifiers.get(keycode)

        if not entries:
            if keycode in self._all_modifier_keycodes and self._active_modifiers:
                for _name, (codes, mask, side_mask) in MACOS_MODIFIER_KEYS.items():
                    if keycode in codes and self._is_modifier_down(flags, mask, side_mask):
                        actions.extend(self._cancel_active_modifiers())
                        break
            return actions

        for name, generic_mask, side_mask in entries:
            is_down = self._is_modifier_down(flags, generic_mask, side_mask)
            if is_down:
                if name not in self._active_modifiers:
                    if self._active_modifiers:
                        actions.extend(self._cancel_active_modifiers())
                    self._active_modifiers.add(name)
                    self._cancelled_modifiers.discard(name)
                    actions.append(('keydown', name))
            else:
                if name in self._active_modifiers:
                    self._active_modifiers.remove(name)
                    was_cancelled = name in self._cancelled_modifiers
                    self._cancelled_modifiers.discard(name)
                    if not was_cancelled:
                        actions.append(('keyup', name))
        return actions

    def on_key_down(self, keycode: int, is_autorepeat: bool = False) -> Tuple[bool, List[Tuple[str, str]]]:
        actions: List[Tuple[str, str]] = []
        if self._active_modifiers:
            actions.extend(self._cancel_active_modifiers())

        name = MACOS_KEYCODE_TO_NAME.get(keycode)
        if not name or name not in self.watched_keys:
            return False, actions

        suppress = self.watched_keys[name]
        if is_autorepeat or name in self._active_regular_keys:
            return suppress, actions

        self._active_regular_keys.add(name)
        actions.append(('keydown', name))
        return suppress, actions

    def on_key_up(self, keycode: int) -> Tuple[bool, List[Tuple[str, str]]]:
        name = MACOS_KEYCODE_TO_NAME.get(keycode)
        if not name or name not in self.watched_keys:
            return False, []

        suppress = self.watched_keys[name]
        if name in self._active_regular_keys:
            self._active_regular_keys.discard(name)
            return suppress, [('keyup', name)]
        return suppress, []

    def on_mouse_button(self, button_number: int, is_down: bool) -> Tuple[bool, List[Tuple[str, str]]]:
        name = MACOS_MOUSE_BUTTON_MAP.get(button_number)
        if not name or name not in self.watched_keys:
            return False, []

        suppress = self.watched_keys[name]
        action = 'mouse_down' if is_down else 'mouse_up'
        return suppress, [(action, name)]


def is_accessibility_trusted(prompt: bool = False) -> bool:
    """检查当前进程是否已获 macOS 辅助功能权限（AXIsProcessTrusted 位于 ApplicationServices）。"""
    try:
        import ApplicationServices as app_services

        if prompt:
            options = {app_services.kAXTrustedCheckOptionPrompt: True}
            return bool(app_services.AXIsProcessTrustedWithOptions(options))
        return bool(app_services.AXIsProcessTrusted())
    except Exception as exc:
        logger.warning(f"检测辅助功能权限失败: {exc}")
        return False


def is_input_monitoring_granted() -> bool:
    """检查当前进程是否已获 macOS 输入监控权限（提示性探测，真理仍以 tap 活体探针为准）。"""
    try:
        import Quartz

        if hasattr(Quartz, "CGPreflightListenEventAccess"):
            return bool(Quartz.CGPreflightListenEventAccess())
        return True
    except Exception as exc:
        logger.warning(f"检测输入监控权限失败: {exc}")
        return False


def request_input_monitoring() -> bool:
    """向系统请求输入监控权限（应在辅助功能已就绪后串行调用）。"""
    try:
        import Quartz

        if hasattr(Quartz, "CGRequestListenEventAccess"):
            return bool(Quartz.CGRequestListenEventAccess())
        return True
    except Exception as exc:
        logger.warning(f"请求输入监控权限失败: {exc}")
        return False


def permission_status() -> Dict[str, bool]:
    return {
        "accessibility": is_accessibility_trusted(prompt=False),
        "input_monitoring": is_input_monitoring_granted(),
    }


def _post_probe_ping() -> bool:
    """发送一发带 _PING_EVENT_TAG 标记的合成键事件，供启动活体校验吞掉。"""
    try:
        import Quartz

        source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        ev = Quartz.CGEventCreateKeyboardEvent(source, _PING_KEYCODE, True)
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, _PING_EVENT_TAG)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return True
    except Exception as exc:
        logger.debug(f"发送 CGEventTap 活体探针失败: {exc}")
        return False


class MacOSEventTapListener:
    """
    基于 Quartz CGEventTap 的全局键盘与鼠标侧键监听器。

    tap_state 取值：
    - 'starting'         : 正在启动/探测
    - 'need_ax'          : 缺少辅助功能权限（第 1 阶段）
    - 'need_im'          : 辅助功能已就绪，但缺少输入监控权限（第 2 阶段）
    - 'stale_permission' : 权限探测为真但活体探针无回声（重签导致旧 TCC 记录失效）
    - 'revoked'          : 运行中被撤权或超时超预算
    - 'ready'            : tap 已创建且活体探针验证通过
    - 'error'            : 依赖缺失或其他异常
    """

    def __init__(
        self,
        watched_keys: Dict[str, bool],
        on_action: Callable[[str, str], None],
        listen_keyboard: bool = True,
        listen_mouse: bool = True,
    ):
        self._state_machine = MacOSKeyStateMachine(watched_keys)
        self._on_action = on_action
        self._listen_keyboard = listen_keyboard
        self._listen_mouse = listen_mouse

        self._dispatcher = ThreadPoolExecutor(max_workers=1, thread_name_prefix="MacOSShortcut")
        self._thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()
        self._tap_created_event = threading.Event()
        self._ping_received = threading.Event()
        self._run_loop = None
        self._tap = None
        self._tap_callback_ref = None
        self._timeout_times: List[float] = []
        self._last_real_event_ts: float = 0.0
        self._stopping: bool = False

        self.tap_ready: bool = False
        self.tap_state: str = "starting"
        self.error: Optional[str] = None

    def start(self, timeout: float = 3.0) -> bool:
        if self._thread and self._thread.is_alive() and self.tap_ready:
            return True

        # 若此前存在未就绪的残留线程，先干净停止
        if self._thread and self._thread.is_alive():
            self._stop_tap_only()

        if self._dispatcher is None:
            self._dispatcher = ThreadPoolExecutor(max_workers=1, thread_name_prefix="MacOSShortcut")

        self._stopping = False
        self.tap_ready = False
        self.tap_state = "starting"
        self.error = None
        self._timeout_times.clear()
        self._last_real_event_ts = 0.0
        self._ready_event.clear()
        self._tap_created_event.clear()
        self._ping_received.clear()

        self._thread = threading.Thread(
            target=self._run, name="MacOSEventTapThread", daemon=True
        )
        self._thread.start()

        # 等待 tap 创建或提前因缺权退出
        self._tap_created_event.wait(timeout=min(timeout, 1.5))
        if self._tap is None:
            self._ready_event.wait(timeout=0.5)
            return False

        # tap 已创建并进入 RunLoop，执行单次启动活体 ping 校验（识破 stale 死 tap）
        if self._probe_tap_alive():
            self.tap_ready = True
            self.tap_state = "ready"
            self.error = None
            logger.info("macOS Quartz CGEventTap 启动活体校验通过")
            return True

        # 活体校验未通过：关闭死 tap 并精确归因
        self._stop_tap_only()
        if not is_accessibility_trusted(prompt=False):
            self.tap_state = "need_ax"
            self.error = "缺少 macOS「辅助功能」权限，请在系统设置中勾选 CapsWriter 后重启。"
        elif not is_input_monitoring_granted():
            self.tap_state = "need_im"
            self.error = "缺少 macOS「输入监控」权限，请在系统设置中勾选 CapsWriter 后重启。"
        else:
            self.tap_state = "stale_permission"
            self.error = (
                "检测到旧签名权限失效（stale tap：权限开关虽开启但回调收不到事件）。"
                "请运行 `capswriter reset-permissions` 或从菜单栏重置后重新勾选并重启。"
            )
        logger.warning(self.error)
        return False

    def _probe_tap_alive(self) -> bool:
        """发送最多 _PING_ATTEMPTS 次打标合成事件，确认 CGEventTap 回调真实收到事件。"""
        if self._last_real_event_ts > 0 or self._ping_received.is_set():
            return True
        for _ in range(_PING_ATTEMPTS):
            if self._stopping or self._tap is None:
                return False
            _post_probe_ping()
            if self._ping_received.wait(timeout=_PING_INTERVAL_S) or self._last_real_event_ts > 0:
                return True
        return False

    def check_health(self) -> str:
        """运行期轻量健康检查：校验 tap 仍处于系统启用状态。"""
        if self.tap_state != "ready" or self._tap is None:
            return self.tap_state
        try:
            import Quartz

            if not self._thread or not self._thread.is_alive() or not Quartz.CGEventTapIsEnabled(self._tap):
                self._cancel_inputs()
                self.tap_ready = False
                self.tap_state = "need_ax" if not is_accessibility_trusted(prompt=False) else "revoked"
                self.error = "全局快捷键监听已被系统禁用（可能权限被撤销），请检查系统设置并重启 CapsWriter。"
                logger.warning(self.error)
        except Exception:
            pass
        return self.tap_state

    def _stop_tap_only(self) -> None:
        self._stopping = True
        try:
            import Quartz

            if self._tap is not None:
                try:
                    Quartz.CGEventTapEnable(self._tap, False)
                except Exception:
                    pass
            if self._run_loop is not None:
                try:
                    Quartz.CFRunLoopStop(self._run_loop)
                except Exception:
                    pass
        except Exception:
            pass

        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._tap = None
        self._run_loop = None
        self.tap_ready = False

    def stop(self) -> None:
        self._stop_tap_only()
        if self._dispatcher is not None:
            self._cancel_inputs()
            self._dispatcher.shutdown(wait=False)
            self._dispatcher = None

    def _dispatch(self, actions: List[Tuple[str, str]]) -> None:
        if self._dispatcher is None:
            return
        for action, key_name in actions:
            self._dispatcher.submit(self._safe_invoke, action, key_name)

    def _safe_invoke(self, action: str, key_name: str) -> None:
        try:
            self._on_action(action, key_name)
        except Exception as exc:
            logger.error(f"处理 macOS 快捷键动作失败 ({action}, {key_name}): {exc}", exc_info=True)

    def _cancel_inputs(self) -> None:
        # 监听中断期间可能错过松键，即使立即恢复也要结束本次录音。
        self._state_machine = MacOSKeyStateMachine(self._state_machine.watched_keys)
        self._dispatch([("cancel_all", "")])

    def _handle_tap_disabled(self, Quartz, event_type) -> None:
        if self._stopping or self._tap is None:
            return

        self._cancel_inputs()
        if event_type == Quartz.kCGEventTapDisabledByTimeout:
            now = time.monotonic()
            self._timeout_times = [t for t in self._timeout_times if now - t <= _TIMEOUT_WINDOW_S]
            self._timeout_times.append(now)
            if len(self._timeout_times) <= _TIMEOUT_MAX_IN_WINDOW:
                logger.warning(
                    f"CGEventTap 回调超时（{len(self._timeout_times)}/{_TIMEOUT_MAX_IN_WINDOW}），立即重新启用"
                )
                Quartz.CGEventTapEnable(self._tap, True)
                return
            self.tap_ready = False
            self.tap_state = "revoked"
            self.error = "CGEventTap 连续超时超过预算，已停止监听，请重启 CapsWriter。"
            logger.error(self.error)
            Quartz.CFRunLoopStop(self._run_loop)
            return

        # kCGEventTapDisabledByUserInput：通常为撤权或安全输入场；仅在仍有权限时尝试恢复
        if is_accessibility_trusted(prompt=False):
            Quartz.CGEventTapEnable(self._tap, True)
            if Quartz.CGEventTapIsEnabled(self._tap):
                logger.debug("CGEventTap (UserInput) 已恢复启用")
                return
        self.tap_ready = False
        self.tap_state = "need_ax" if not is_accessibility_trusted(prompt=False) else "revoked"
        self.error = "全局快捷键监听已被系统撤销，请确认权限开启后重启 CapsWriter。"
        logger.warning(self.error)

    def _run(self) -> None:
        try:
            import Quartz
        except ImportError as exc:
            self.tap_state = "error"
            self.error = f"缺少 pyobjc-framework-Quartz: {exc}"
            try:
                logger.error(self.error)
            finally:
                self._tap_created_event.set()
                self._ready_event.set()
            return

        # 阶段 1：严格先校验辅助功能；缺失时不触碰 CGEventTap / 输入监控，避免并发顺序坑
        if not is_accessibility_trusted(prompt=False):
            self.tap_state = "need_ax"
            self.error = "缺少 macOS「辅助功能」权限，请在「系统设置 → 隐私与安全性 → 辅助功能」中勾选 CapsWriter。"
            try:
                logger.warning(self.error)
            finally:
                self._tap_created_event.set()
                self._ready_event.set()
            return

        # 阶段 2：辅助功能就绪后创建主动 CGEventTap（同时触发系统在输入监控列表中注册本 App）
        mask = 0
        if self._listen_keyboard:
            mask |= (
                Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged)
                | Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
                | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp)
            )
        if self._listen_mouse:
            mask |= (
                Quartz.CGEventMaskBit(Quartz.kCGEventOtherMouseDown)
                | Quartz.CGEventMaskBit(Quartz.kCGEventOtherMouseUp)
            )
        # 活体 ping 使用 keyDown，即使只配置了鼠标键也确保能收到探针
        mask |= Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)

        def callback(proxy, event_type, event, refcon):
            if event_type in (
                Quartz.kCGEventTapDisabledByTimeout,
                Quartz.kCGEventTapDisabledByUserInput,
            ):
                self._handle_tap_disabled(Quartz, event_type)
                return event

            user_data = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData)
            if user_data == _PING_EVENT_TAG:
                self._ping_received.set()
                return None  # 吞掉探针事件，不透传给任何前台应用
            if user_data == MACOS_SYNTHETIC_EVENT_TAG:
                return event

            if self._stopping or self.tap_state not in ("starting", "ready"):
                return event
            self._last_real_event_ts = time.monotonic()

            if event_type == Quartz.kCGEventFlagsChanged:
                keycode = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
                flags = int(Quartz.CGEventGetFlags(event))
                actions = self._state_machine.on_flags_changed(keycode, flags)
                if actions:
                    logger.debug(f"[CGEventTap] flagsChanged keycode={keycode:#x} flags={flags:#x} -> {actions}")
                    self._dispatch(actions)
                return event

            if event_type == Quartz.kCGEventKeyDown:
                keycode = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
                autorepeat = bool(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat))
                suppress, actions = self._state_machine.on_key_down(keycode, autorepeat)
                if actions:
                    logger.debug(f"[CGEventTap] keyDown keycode={keycode:#x} -> {actions}")
                    self._dispatch(actions)
                return None if suppress else event

            if event_type == Quartz.kCGEventKeyUp:
                keycode = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
                suppress, actions = self._state_machine.on_key_up(keycode)
                if actions:
                    self._dispatch(actions)
                return None if suppress else event

            if event_type in (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp):
                button_num = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGMouseEventButtonNumber))
                suppress, actions = self._state_machine.on_mouse_button(
                    button_num, event_type == Quartz.kCGEventOtherMouseDown
                )
                if actions:
                    self._dispatch(actions)
                return None if suppress else event

            return event

        self._tap_callback_ref = callback
        tap = Quartz.CGEventTapCreate(
            Quartz.kCGHIDEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionDefault,
            mask,
            callback,
            None,
        )
        if tap is None:
            if not is_input_monitoring_granted():
                self.tap_state = "need_im"
                self.error = "缺少 macOS「输入监控」权限，请在「系统设置 → 隐私与安全性 → 输入监控」中勾选 CapsWriter 后重启。"
            else:
                self.tap_state = "stale_permission"
                self.error = "CGEventTap 创建失败，可能存在旧签名权限记录，请重置权限后重新勾选并重启。"
            try:
                logger.warning(self.error)
            finally:
                self._tap_created_event.set()
                self._ready_event.set()
            return

        self._tap = tap
        source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        self._run_loop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(self._run_loop, source, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        self._tap_created_event.set()
        self._ready_event.set()

        try:
            Quartz.CFRunLoopRun()
        finally:
            if not self._stopping and self.tap_ready:
                self.tap_ready = False
                self.tap_state = "revoked"
                self._cancel_inputs()
