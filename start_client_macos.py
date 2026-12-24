#!/usr/bin/env python3
# coding: utf-8
"""
CapsWriter macOS 原生菜单栏应用入口（点击 CapsWriter.app 即可运行完整流程）。

核心行为：
- 单实例保护：重复点击 App 不会产生多个菜单栏图标；
- 自动托管本地服务端：本机模式且端口空闲时自动拉起 start_server.py，退出时一并清理；
- 串行两阶段权限引导：先引导「辅助功能」，就绪后再触发「输入监控」注册与启动活体校验，
  规避并发请求冲突并识破重签导致的 stale 死 tap；
- 主线程运行 NSApplication + 原生 NSStatusItem，子线程运行 CapsWriterClient。
"""

from __future__ import annotations

import atexit
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
os.chdir(PROJECT_ROOT)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

STATE_DIR = Path.home() / '.capswriter' / 'state'
CLIENT_PID_FILE = STATE_DIR / 'client.pid'
SERVER_PID_FILE = STATE_DIR / 'server.pid'

_client = None
_client_lock = threading.Lock()
_managed_server_pid: int | None = None
_server_mode = 'starting'  # 'managed' | 'existing' | 'remote' | 'starting' | 'error'
_server_error: str | None = None
_im_requested_once = False

_status_item = None
_status_menu = None
_menu_controller = None
_menu_header_item = None
_menu_server_item = None
_menu_action_item = None
_menu_copy_item = None
_menu_mic_item = None
_last_icon_key = None
_last_sigint_time = 0.0


def _pid_alive(path: Path) -> int | None:
    try:
        pid = int(path.read_text(encoding='utf-8').strip())
        if pid == os.getpid():
            return None
        os.kill(pid, 0)
        return pid
    except Exception:
        return None


def _write_pid(path: Path, pid: int) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(str(pid), encoding='utf-8')


def _clear_pid(path: Path, expected_pid: int) -> None:
    try:
        if path.exists() and path.read_text(encoding='utf-8').strip() == str(expected_pid):
            path.unlink(missing_ok=True)
    except Exception:
        pass


def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_local_addr(addr: str) -> bool:
    return addr.strip().lower() in ('127.0.0.1', 'localhost', '::1', '0.0.0.0')


def _ensure_local_server() -> None:
    """在本地模式下自动启动 start_server.py（若尚未运行）。"""
    global _managed_server_pid, _server_mode, _server_error

    from config_client import ClientConfig
    host = str(ClientConfig.addr)
    port = int(ClientConfig.port)

    if not _is_local_addr(host):
        _server_mode = 'remote'
        return

    check_host = '127.0.0.1' if host == '0.0.0.0' else host
    if _port_open(check_host, port) or _pid_alive(SERVER_PID_FILE):
        _server_mode = 'existing'
        return

    venv_py = PROJECT_ROOT / '.venv' / 'bin' / 'python'
    py = str(venv_py) if venv_py.exists() else sys.executable
    log_dir = PROJECT_ROOT / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env['PATH'] = '/opt/homebrew/bin:/usr/local/bin:' + env.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin')

    try:
        log_fp = (log_dir / 'server_console.log').open('a', encoding='utf-8')
        proc = subprocess.Popen(
            [py, str(PROJECT_ROOT / 'start_server.py')],
            cwd=str(PROJECT_ROOT),
            env=env,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log_fp,
            stderr=subprocess.STDOUT,
        )
        log_fp.close()
        _managed_server_pid = proc.pid
        _write_pid(SERVER_PID_FILE, proc.pid)
        _server_mode = 'managed'
    except Exception as exc:
        _server_mode = 'error'
        _server_error = str(exc)
        print(f"[CapsWriter.app] 自动启动本地服务端失败: {exc}", file=sys.stderr)


def _stop_managed_server() -> None:
    """仅停止由本 App 进程自动拉起的本地服务端。"""
    global _managed_server_pid
    pid = _managed_server_pid
    _managed_server_pid = None
    if pid is None:
        return
    try:
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.08)
    except ProcessLookupError:
        pass
    except Exception:
        pass
    _clear_pid(SERVER_PID_FILE, pid)


def _get_client():
    with _client_lock:
        return _client


def _recent_text() -> str | None:
    c = _get_client()
    if c is None:
        return None
    st = getattr(c, 'state', None)
    if st is None:
        return None
    return getattr(st, 'last_output_text', None) or getattr(st, 'last_recognition_text', None)


def _tap_state() -> str:
    c = _get_client()
    if c is None:
        return 'starting'
    return c.shortcut.macos_tap_state


def _sf_symbol(name: str):
    try:
        from AppKit import NSImage
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, "CapsWriter")
        if img is not None:
            img.setTemplate_(True)
        return img
    except Exception:
        return None


def _update_status_icon(recording: bool = False) -> None:
    """刷新菜单栏图标（仅在状态变化时重绘）。"""
    global _last_icon_key
    if _status_item is None:
        return
    btn = _status_item.button()
    if btn is None:
        return

    c = _get_client()
    tstate = _tap_state()
    if recording:
        symbol = 'waveform.circle.fill'
        tooltip = 'CapsWriter · 录音中'
    elif tstate in ('need_ax', 'need_im', 'stale_permission', 'revoked', 'error'):
        symbol = 'mic.slash'
        tooltip = 'CapsWriter · 需要完成权限配置（点击菜单栏图标查看）'
    elif c is None or not c.ws.is_connected:
        symbol = 'mic.badge.ellipsis'
        tooltip = 'CapsWriter · 正在加载本地识别模型…'
    else:
        symbol = 'mic.fill'
        tooltip = 'CapsWriter · 已就绪（按住 Fn 说话）'

    icon_key = (symbol, tooltip)
    if icon_key == _last_icon_key:
        return
    _last_icon_key = icon_key

    img = _sf_symbol(symbol) or _sf_symbol('mic.fill')
    if img is not None:
        btn.setImage_(img)
    else:
        btn.setTitle_('●' if recording else 'CW')
    btn.setToolTip_(tooltip)


def _status_title() -> str:
    c = _get_client()
    if c is None:
        return '⚪️ CapsWriter · 启动中…'
    tstate = _tap_state()
    if tstate == 'need_ax':
        return '🔴 CapsWriter · 第 1 步：请开启「辅助功能」权限'
    if tstate == 'need_im':
        return '🔴 CapsWriter · 第 2 步：请开启「输入监控」权限'
    if tstate == 'stale_permission':
        return '🔴 CapsWriter · 权限签名已过期（需重置后重新勾选）'
    if tstate in ('revoked', 'error'):
        return '🔴 CapsWriter · 快捷键监听异常，请重启'
    if c.state.recording:
        return '🔵 CapsWriter · 录音中'
    if not c.ws.is_connected:
        if _server_mode == 'error':
            return '🔴 CapsWriter · 本地服务启动失败（请查看日志）'
        return '🟡 CapsWriter · 正在加载模型 / 等待连接…'
    keys = [s.key.upper() for s in c.shortcut.shortcuts if s.enabled]
    hint = '/'.join(keys[:2]) if keys else '已就绪'
    return f'🟢 CapsWriter · 运行正常 ({hint})'


def _server_status_title() -> str:
    from config_client import ClientConfig
    addr = f"{ClientConfig.addr}:{ClientConfig.port}"
    labels = {
        'managed': f"服务端：本机自动托管 ({addr})",
        'existing': f"服务端：复用已有实例 ({addr})",
        'remote': f"服务端：远程连接 ({addr})",
        'starting': f"服务端：正在初始化 ({addr})",
        'error': f"服务端：启动失败 ({_server_error or '见日志'})",
    }
    return labels.get(_server_mode, f"服务端：{addr}")


def _spawn_cli(cmd: str) -> None:
    venv_py = PROJECT_ROOT / '.venv' / 'bin' / 'python'
    py = str(venv_py) if venv_py.exists() else sys.executable
    cli = PROJECT_ROOT / 'macos' / 'capswriter.py'
    try:
        subprocess.Popen(
            [py, str(cli), cmd],
            cwd=str(PROJECT_ROOT),
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        print(f"[CapsWriter.app] 执行 capswriter {cmd} 失败: {exc}", file=sys.stderr)


def main() -> int:
    if any(os.path.exists(arg) for arg in sys.argv[1:]):
        from core.client import CapsWriterClient
        CapsWriterClient(enable_tray=False).start()
        return 0

    existing_client = _pid_alive(CLIENT_PID_FILE)
    if existing_client is not None:
        print(f"[CapsWriter.app] 已有客户端实例在运行 (PID {existing_client})，跳过重复启动。")
        return 0

    from AppKit import (
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSControlStateValueOff,
        NSControlStateValueOn,
        NSImage,
        NSMenu,
        NSMenuItem,
        NSPasteboard,
        NSPasteboardTypeString,
        NSStatusBar,
        NSVariableStatusItemLength,
    )
    from Foundation import NSObject, NSTimer
    from PyObjCTools import AppHelper

    nsapp = NSApplication.sharedApplication()
    nsapp.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    icns = PROJECT_ROOT / 'CapsWriter.app' / 'Contents' / 'Resources' / 'app-icon.icns'
    if icns.exists():
        img = NSImage.alloc().initWithContentsOfFile_(str(icns))
        if img is not None and img.isValid():
            nsapp.setApplicationIconImage_(img)

    my_pid = os.getpid()
    _write_pid(CLIENT_PID_FILE, my_pid)
    atexit.register(_clear_pid, CLIENT_PID_FILE, my_pid)

    def _critical_cleanup() -> None:
        def _watchdog():
            time.sleep(2.5)
            os._exit(0)
        threading.Thread(target=_watchdog, daemon=True, name="CleanupWatchdog").start()

        global _client
        with _client_lock:
            c = _client
            _client = None
        if c is not None:
            try:
                c.stop()
            except Exception:
                pass
        _stop_managed_server()
        _clear_pid(CLIENT_PID_FILE, my_pid)
        os._exit(0)

    sig_r, sig_w = os.pipe()
    os.set_blocking(sig_w, False)

    def _sigterm_watcher() -> None:
        while True:
            try:
                data = os.read(sig_r, 64)
            except OSError:
                return
            if not data:
                return
            if signal.SIGTERM in data:
                _critical_cleanup()

    def _on_sigint(signum, frame) -> None:
        global _last_sigint_time
        now = time.time()
        if now - _last_sigint_time > 1.0:
            _last_sigint_time = now
            print("\n收到 SIGINT，1 秒内再次按下将会退出...", flush=True)
        else:
            _critical_cleanup()

    signal.signal(signal.SIGTERM, lambda s, f: _critical_cleanup())
    signal.signal(signal.SIGINT, _on_sigint)
    signal.set_wakeup_fd(sig_w)
    threading.Thread(target=_sigterm_watcher, daemon=True, name="SigtermWatcher").start()

    def _maybe_advance_serial_permission_guide() -> None:
        """串行权限推进：AX 一旦就绪立即重试建 tap；进入 need_im 时再串行请求输入监控。"""
        global _im_requested_once
        c = _get_client()
        if c is None or c.shortcut.macos_listener is None:
            return
        listener = c.shortcut.macos_listener
        state = listener.tap_state

        from core.client.shortcut.macos_listener import (
            is_accessibility_trusted,
            request_input_monitoring,
        )

        if state == 'need_ax' and is_accessibility_trusted(prompt=False):
            # 第 1 阶段 AX 刚开启 -> 立即尝试建 tap + 活体探针，无需等待重启
            if not listener.start() and listener.tap_state == 'need_im' and not _im_requested_once:
                _im_requested_once = True
                request_input_monitoring()
        elif state == 'need_im' and not _im_requested_once:
            _im_requested_once = True
            request_input_monitoring()

    class _MenuController(NSObject):
        def refreshIcon_(self, recording):
            _update_status_icon(bool(recording))

        def pollStatus_(self, timer):
            _maybe_advance_serial_permission_guide()
            c = _get_client()
            _update_status_icon(bool(c and c.state.recording))

        def menuNeedsUpdate_(self, menu):
            c = _get_client()
            tstate = _tap_state()
            if _menu_header_item is not None:
                _menu_header_item.setTitle_(_status_title())
            if _menu_server_item is not None:
                _menu_server_item.setTitle_(_server_status_title())
            if _menu_copy_item is not None:
                _menu_copy_item.setEnabled_(bool(_recent_text()))
            self._sync_action_item(tstate)
            _update_status_icon(bool(c and c.state.recording))
            self._rebuild_mic_submenu()

        def _sync_action_item(self, tstate: str):
            if _menu_action_item is None:
                return
            if tstate == 'need_ax':
                _menu_action_item.setTitle_('打开「辅助功能」设置并定位 App')
                _menu_action_item.setRepresentedObject_('ax')
                _menu_action_item.setHidden_(False)
            elif tstate == 'need_im':
                _menu_action_item.setTitle_('打开「输入监控」设置并定位 App')
                _menu_action_item.setRepresentedObject_('im')
                _menu_action_item.setHidden_(False)
            elif tstate == 'stale_permission':
                _menu_action_item.setTitle_('重置失效权限记录并打开设置')
                _menu_action_item.setRepresentedObject_('reset')
                _menu_action_item.setHidden_(False)
            else:
                _menu_action_item.setHidden_(True)

        def handlePermissionAction_(self, sender):
            action = str(sender.representedObject() or 'ax')
            app_bundle = PROJECT_ROOT / 'CapsWriter.app'
            if action == 'reset':
                for svc in ('Accessibility', 'ListenEvent'):
                    subprocess.run(['tccutil', 'reset', svc, 'com.sjfeng.capswriter.client'], check=False)
                pane = 'x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility'
            elif action == 'im':
                pane = 'x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent'
            else:
                pane = 'x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility'
            subprocess.Popen(['open', pane])
            if app_bundle.exists():
                subprocess.Popen(['open', '-R', str(app_bundle)])

        def _rebuild_mic_submenu(self):
            if _menu_mic_item is None:
                return
            submenu = NSMenu.alloc().init()
            submenu.setAutoenablesItems_(False)
            c = _get_client()
            current_pref = c.stream.device_preference if c is not None else 'default'

            def add_choice(title: str, pref: str):
                it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, 'selectMic:', '')
                it.setTarget_(self)
                it.setRepresentedObject_(pref)
                it.setState_(NSControlStateValueOn if current_pref == pref else NSControlStateValueOff)
                submenu.addItem_(it)

            add_choice('跟随系统默认', 'default')
            add_choice('优先 Mac 内建麦克风', 'builtin')
            if c is not None:
                devices = c.stream.list_input_devices()
                if devices:
                    submenu.addItem_(NSMenuItem.separatorItem())
                    for _idx, name in devices:
                        add_choice(name, name)
            submenu.addItem_(NSMenuItem.separatorItem())
            refresh_it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                '刷新设备列表', 'refreshMicDevices:', ''
            )
            refresh_it.setTarget_(self)
            submenu.addItem_(refresh_it)
            _menu_mic_item.setSubmenu_(submenu)

        def selectMic_(self, sender):
            pref = str(sender.representedObject() or 'default')
            c = _get_client()
            if c is not None:
                c.stream.set_device_preference(pref)

        def refreshMicDevices_(self, sender):
            c = _get_client()
            if c is not None:
                c.stream.reopen()

        def copyRecent_(self, sender):
            text = _recent_text()
            if not text:
                return
            pb = NSPasteboard.generalPasteboard()
            pb.clearContents()
            pb.setString_forType_(text, NSPasteboardTypeString)

        def openDiary_(self, sender):
            folder = PROJECT_ROOT / time.strftime('%Y') / time.strftime('%m')
            folder.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(['open', str(folder)])

        def editHotwords_(self, sender):
            subprocess.Popen(['open', '-t', str(PROJECT_ROOT / 'hot.txt')])

        def editConfig_(self, sender):
            subprocess.Popen(['open', '-t', str(PROJECT_ROOT / 'config_client.py')])

        def openLogs_(self, sender):
            log_dir = PROJECT_ROOT / 'logs'
            log_dir.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(['open', str(log_dir)])

        def restartApp_(self, sender):
            _spawn_cli('restart')

        def quitApp_(self, sender):
            _critical_cleanup()

    global _menu_controller, _menu_header_item, _menu_server_item
    global _menu_action_item, _menu_copy_item, _menu_mic_item, _status_menu, _status_item
    controller = _MenuController.alloc().init()
    _menu_controller = controller

    def _build_menu():
        global _menu_header_item, _menu_server_item, _menu_action_item, _menu_copy_item, _menu_mic_item
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)

        def add_item(title, action, symbol=None, enabled=True):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, '')
            if action is not None:
                it.setTarget_(controller)
            it.setEnabled_(enabled)
            if symbol:
                img = _sf_symbol(symbol)
                if img is not None:
                    it.setImage_(img)
            menu.addItem_(it)
            return it

        _menu_header_item = add_item('⚪️ CapsWriter · 启动中…', None, enabled=False)
        _menu_server_item = add_item('服务端：初始化中…', None, enabled=False)
        _menu_action_item = add_item('打开权限设置并定位 App', 'handlePermissionAction:', symbol='lock.shield')
        _menu_action_item.setHidden_(True)

        menu.addItem_(NSMenuItem.separatorItem())
        _menu_copy_item = add_item('复制最近结果', 'copyRecent:', symbol='doc.on.clipboard', enabled=False)
        _menu_mic_item = add_item('麦克风设备', None, symbol='mic')
        menu.addItem_(NSMenuItem.separatorItem())
        add_item('编辑热词 (hot.txt)', 'editHotwords:', symbol='square.and.pencil')
        add_item('打开日记目录', 'openDiary:', symbol='folder')
        add_item('编辑配置', 'editConfig:', symbol='gearshape')
        add_item('查看日志目录', 'openLogs:', symbol='doc.text')
        menu.addItem_(NSMenuItem.separatorItem())
        add_item('重启 CapsWriter', 'restartApp:', symbol='arrow.clockwise')
        add_item('退出 CapsWriter', 'quitApp:', symbol='power')
        menu.setDelegate_(controller)
        return menu

    def _install_status_item() -> None:
        global _status_item, _status_menu
        item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        item.setAutosaveName_("CapsWriterStatusItem")
        _status_menu = _build_menu()
        item.setMenu_(_status_menu)
        _status_item = item
        _update_status_icon(False)

    def _on_recording_change(recording: bool) -> None:
        controller.performSelectorOnMainThread_withObject_waitUntilDone_(
            'refreshIcon:', bool(recording), False
        )

    def _run_client() -> None:
        global _client
        try:
            _ensure_local_server()

            from core.client.app import CapsWriterClient

            client = CapsWriterClient(
                enable_tray=False,
                on_recording_change=_on_recording_change,
            )
            with _client_lock:
                _client = client
            controller.performSelectorOnMainThread_withObject_waitUntilDone_(
                'refreshIcon:', False, False
            )
            client.start(register_signals=False)
        except Exception as exc:
            print(f"[CapsWriter.app] 客户端异常退出: {exc}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
        finally:
            nsapp.performSelectorOnMainThread_withObject_waitUntilDone_('terminate:', None, False)

    def _start_client_thread() -> None:
        threading.Thread(target=_run_client, name="CapsWriterClientThread", daemon=True).start()

    class _AppDelegate(NSObject):
        def applicationDidFinishLaunching_(self, notification):
            _install_status_item()
            NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                2.0, controller, 'pollStatus:', None, True
            )

            # 串行权限引导第 1 阶段：仅在缺失辅助功能时触发系统弹窗；绝不同步并发请求输入监控
            try:
                from core.client.shortcut.macos_listener import is_accessibility_trusted
                if not is_accessibility_trusted(prompt=False):
                    is_accessibility_trusted(prompt=True)
            except Exception:
                pass

            try:
                import AVFoundation as avf
                status = avf.AVCaptureDevice.authorizationStatusForMediaType_(avf.AVMediaTypeAudio)
                if status == 0:
                    def _on_mic_perm(granted):
                        if not granted:
                            print("[CapsWriter.app] 未授予麦克风权限", file=sys.stderr)
                        _start_client_thread()
                    avf.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                        avf.AVMediaTypeAudio, _on_mic_perm
                    )
                    return
            except Exception as exc:
                print(f"[CapsWriter.app] AVFoundation 权限检查失败，继续启动: {exc}", file=sys.stderr)

            _start_client_thread()

        def applicationWillTerminate_(self, notification):
            _critical_cleanup()

    delegate = _AppDelegate.alloc().init()
    nsapp.setDelegate_(delegate)
    AppHelper.runEventLoop()
    _critical_cleanup()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
