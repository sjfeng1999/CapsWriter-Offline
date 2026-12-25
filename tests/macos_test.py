"""macOS 适配的离线回归检查，覆盖 Fn 状态机、变采样率重采样、按需开流、剪贴板粘贴与统一内存预加载。"""
import asyncio
import platform
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import numpy as np

from core.client.shortcut.macos_listener import MacOSKeyStateMachine
from core.server.engines.model_info import ModelInfo
from core.server.worker import disfluency
from core.server.worker.disfluency import DictationCorrector

with patch.dict(sys.modules, {"sounddevice": MagicMock(), "core.client.app": MagicMock()}):
    from core.client.audio import recorder, stream as audio_stream


class MacOSKeyStateMachineTest(unittest.TestCase):
    FN_CODE = 0x3F
    FN_MASK = 0x00800000
    GLOBE_CODE = 0xB3
    CMD_R_CODE = 0x36
    CMD_MASK = 0x00100000
    CMD_R_SIDE = 0x0010
    CMD_L_SIDE = 0x0008
    F13_CODE = 0x69

    def test_fn_hold_and_release_emits_keydown_then_keyup(self):
        sm = MacOSKeyStateMachine({"fn": False})
        self.assertEqual(sm.on_flags_changed(self.FN_CODE, self.FN_MASK), [("keydown", "fn")])
        # 重复按下标志不重复触发
        self.assertEqual(sm.on_flags_changed(self.FN_CODE, self.FN_MASK), [])
        self.assertEqual(sm.on_flags_changed(self.FN_CODE, 0), [("keyup", "fn")])

    def test_fn_combo_key_cancels_recording_and_suppresses_keyup(self):
        sm = MacOSKeyStateMachine({"fn": False})
        self.assertEqual(sm.on_flags_changed(self.FN_CODE, self.FN_MASK), [("keydown", "fn")])
        # 按住 Fn 期间按下 Backspace (0x33) 取消本次录音
        suppress, actions = sm.on_key_down(0x33, is_autorepeat=False)
        self.assertFalse(suppress)
        self.assertEqual(actions, [("cancel", "fn")])
        # 松开 Fn 时不再触发 finish
        self.assertEqual(sm.on_flags_changed(self.FN_CODE, 0), [])

    def test_arrow_key_and_capslock_flag_do_not_falsely_trigger_fn(self):
        sm = MacOSKeyStateMachine({"fn": False})
        # 方向左键 0x7B 不会触发 fn
        suppress, actions = sm.on_key_down(0x7B, is_autorepeat=False)
        self.assertFalse(suppress)
        self.assertEqual(actions, [])
        # CapsLock 处于开启状态 (0x10000) 时按住/松开外部 Globe 键 (0xB3) 仍正常工作
        self.assertEqual(
            sm.on_flags_changed(self.GLOBE_CODE, 0x00010000 | self.FN_MASK),
            [("keydown", "fn")],
        )
        self.assertEqual(sm.on_flags_changed(self.GLOBE_CODE, 0x00010000), [("keyup", "fn")])

    def test_right_command_distinguishes_left_command_via_side_mask(self):
        sm = MacOSKeyStateMachine({"cmd_r": False})
        self.assertEqual(
            sm.on_flags_changed(0x37, self.CMD_MASK | self.CMD_L_SIDE),
            [],
        )
        self.assertEqual(
            sm.on_flags_changed(self.CMD_R_CODE, self.CMD_MASK | self.CMD_R_SIDE),
            [("keydown", "cmd_r")],
        )
        self.assertEqual(
            sm.on_flags_changed(self.CMD_R_CODE, self.CMD_MASK | self.CMD_L_SIDE),
            [("keyup", "cmd_r")],
        )

    def test_regular_key_autorepeat_and_mouse_x2_suppress(self):
        sm = MacOSKeyStateMachine({"f13": True, "x2": True})
        self.assertEqual(sm.on_key_down(self.F13_CODE, False), (True, [("keydown", "f13")]))
        self.assertEqual(sm.on_key_down(self.F13_CODE, True), (True, []))
        self.assertEqual(sm.on_key_up(self.F13_CODE), (True, [("keyup", "f13")]))
        self.assertEqual(sm.on_mouse_button(4, True), (True, [("mouse_down", "x2")]))
        self.assertEqual(sm.on_mouse_button(4, False), (True, [("mouse_up", "x2")]))


class MacOSResamplerTest(unittest.TestCase):
    def test_16k_passthrough_and_44100_streaming_resampling(self):
        src16 = np.linspace(-0.5, 0.5, 1600, dtype=np.float32)
        out16 = recorder._MicResampler(16000).process(src16, final=True)
        np.testing.assert_array_equal(out16, src16)

        t = np.arange(44100, dtype=np.float64) / 44100.0
        wave = np.sin(2 * np.pi * 440.0 * t).astype(np.float32)
        resampler = recorder._MicResampler(44100)
        chunks = [resampler.process(block, final=(i == 9)) for i, block in enumerate(np.array_split(wave, 10))]
        out = np.concatenate(chunks)
        self.assertAlmostEqual(len(out), 16000, delta=4)
        expected = np.sin(2 * np.pi * 440.0 * (np.arange(len(out)) / 16000.0))
        np.testing.assert_allclose(out[20:-20], expected[20:-20], atol=0.02)


class MacOSAudioSessionTest(unittest.TestCase):
    def test_on_demand_session_opens_and_closes_cleanly(self):
        app = SimpleNamespace(state=SimpleNamespace(stream=None, recording=False, queue_in=None), loop=None)
        mgr = audio_stream.AudioStreamManager(app)
        with patch.object(audio_stream.sys, "platform", "darwin"), \
                patch.object(audio_stream.Config, "macos_open_stream_on_demand", True):
            self.assertFalse(mgr.should_start_immediately())
            fake_stream = MagicMock()
            with patch.object(mgr, "start", side_effect=lambda: setattr(app.state, "stream", fake_stream) or fake_stream) as start_mock, \
                    patch.object(mgr, "stop", side_effect=lambda: setattr(app.state, "stream", None)) as stop_mock:
                self.assertTrue(mgr.start_recording_session())
                start_mock.assert_called_once()
                mgr.stop_recording_session()
                stop_mock.assert_called_once()


class MacOSClipboardTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_paste_preserves_recognized_text_in_clipboard(self):
        from core.client.clipboard import clipboard

        board = Mock()
        copied = []
        with patch.object(clipboard.platform, "system", return_value="Darwin"), \
                patch.object(clipboard, "_snapshot_macos", return_value=(board, ["旧剪贴板"])), \
                patch.object(clipboard, "safe_paste", return_value="新识别文本"), \
                patch.object(clipboard, "safe_copy", side_effect=lambda s: copied.append(s) or True), \
                patch.object(clipboard, "_post_macos_paste", return_value=False):
            pasted = await clipboard.paste_text("新识别文本", restore_clipboard=True)
        self.assertFalse(pasted)
        self.assertEqual(copied, ["新识别文本"])

    async def test_successful_paste_restores_original_clipboard(self):
        from core.client.clipboard import clipboard

        board = Mock()
        copied = []
        with patch.object(clipboard.platform, "system", return_value="Darwin"), \
                patch.object(clipboard, "_snapshot_macos", return_value=(board, ["旧剪贴板"])), \
                patch.object(clipboard, "safe_paste", return_value="新识别文本"), \
                patch.object(clipboard, "safe_copy", side_effect=lambda s: copied.append(s) or True), \
                patch.object(clipboard, "_post_macos_paste", return_value=True), \
                patch.object(clipboard.Config, "macos_paste_restore_delay", 0.0):
            pasted = await clipboard.paste_text("新识别文本", restore_clipboard=True)
        self.assertTrue(pasted)
        self.assertEqual(copied, ["新识别文本"])
        board.writeObjects_.assert_called_once_with(["旧剪贴板"])

    async def test_another_copy_wins_while_paste_is_in_flight(self):
        from core.client.clipboard import clipboard
        board = Mock()
        board.changeCount.side_effect = [5, 6]
        with patch.object(clipboard.platform, "system", return_value="Darwin"), \
                patch.object(clipboard, "_snapshot_macos", return_value=(board, ["旧内容"])), \
                patch.object(clipboard, "safe_paste", return_value="新识别文本"), \
                patch.object(clipboard, "safe_copy", return_value=True), \
                patch.object(clipboard, "_post_macos_paste", return_value=True), \
                patch.object(clipboard.Config, "macos_paste_restore_delay", 0.0):
            await clipboard.paste_text("新识别文本")
        board.clearContents.assert_not_called()

    def test_snapshot_macos_skips_none_marker_uti_and_keeps_real_data(self):
        from core.client.clipboard import clipboard

        class _FakeItem:
            def __init__(self):
                self.saved = {}

            def setData_forType_(self, data, kind):
                self.saved[kind] = data
                return True

        fake_source = Mock()
        fake_source.types.return_value = ["org.nspasteboard.TransientType", "public.utf8-plain-text"]
        fake_source.dataForType_.side_effect = lambda kind: None if "Transient" in kind else b"hello"
        fake_board = Mock()
        fake_board.changeCount.return_value = 7
        fake_board.pasteboardItems.return_value = [fake_source]
        fake_item_cls = Mock()
        fake_item_cls.alloc.return_value.init.side_effect = _FakeItem
        fake_pb_cls = Mock()
        fake_pb_cls.generalPasteboard.return_value = fake_board
        appkit = SimpleNamespace(NSPasteboard=fake_pb_cls, NSPasteboardItem=fake_item_cls)
        with patch.dict(sys.modules, {"AppKit": appkit}):
            board, items = clipboard._snapshot_macos()
        self.assertIs(board, fake_board)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].saved, {"public.utf8-plain-text": b"hello"})

    def test_windows_safe_copy_passes_str_to_pyclip(self):
        from core.client.clipboard import clipboard

        captured = []
        with patch.object(clipboard.platform, "system", return_value="Windows"), \
                patch.object(clipboard.pyclip, "copy", side_effect=captured.append):
            self.assertTrue(clipboard.safe_copy("测试文本"))
        self.assertEqual(captured, ["测试文本"])
        self.assertIsInstance(captured[0], str)


class MacOSServerAdaptationTest(unittest.TestCase):
    def test_apple_silicon_auto_preload_respects_free_memory(self):
        corrector = DictationCorrector(Path("missing.gguf"), True, semantics=False)
        memory = SimpleNamespace(total=64 * 2**30, available=7 * 2**30)
        with patch.dict(sys.modules, psutil=Mock(virtual_memory=lambda: memory)), \
                patch.object(sys, "platform", "darwin"), \
                patch.object(platform, "machine", return_value="arm64"), \
                patch.object(disfluency, "_macos_cpu_brand", return_value="Apple M2 Max"), \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(disfluency, "_load_editor") as load, \
                patch.object(disfluency, "console"):
            corrector.prepare("auto")
            load.assert_not_called()
            memory.available = 16 * 2**30
            corrector.prepare("auto")
            self.assertTrue(corrector.loaded)
            load.assert_called_once()

    def test_model_info_parses_metal_device_lines(self):
        info = ModelInfo(use_gpu=True)
        info.observe("load: using device MTL0 (Apple M2 Max) - 49152 MiB free")
        info.observe("print_info: file type   = Q8_0")
        info.observe("load_tensors: layer   0 assigned to device MTL0, is_swa = 0")
        info.observe("load_tensors: layer   1 assigned to device MTL0, is_swa = 0")
        self.assertIn("MTL0 (Apple M2 Max)", str(info))
        self.assertIn("GPU 层数 2/2", str(info))

    def test_event_tap_refuses_ready_when_permissions_missing(self):
        from core.client.shortcut import macos_listener

        listener = macos_listener.MacOSEventTapListener({"fn": False}, lambda *_: None)
        with patch.object(macos_listener, "is_accessibility_trusted", return_value=False), \
                self.assertLogs("client", level="WARNING"):
            self.assertFalse(listener.start())
            self.assertFalse(listener.tap_ready)
            self.assertEqual(listener.tap_state, "need_ax")
            self.assertIn("辅助功能", listener.error)

    def test_event_tap_ping_probe_detects_stale_permission(self):
        from core.client.shortcut import macos_listener

        listener = macos_listener.MacOSEventTapListener({"fn": False}, lambda *_: None)
        fake_quartz = MagicMock()
        fake_quartz.CGEventTapCreate.return_value = object()
        fake_quartz.CFRunLoopRun.side_effect = lambda: listener._tap_created_event.wait(0.5)
        with patch.dict(sys.modules, {"Quartz": fake_quartz}), \
                patch.object(macos_listener, "is_accessibility_trusted", return_value=True), \
                patch.object(macos_listener, "is_input_monitoring_granted", return_value=True), \
                patch.object(macos_listener, "_probe_attempts", 2, create=True), \
                patch.object(macos_listener, "_PING_ATTEMPTS", 2), \
                patch.object(macos_listener, "_PING_INTERVAL_S", 0.02), \
                patch.object(macos_listener, "_post_probe_ping", return_value=True), \
                self.assertLogs("client", level="WARNING"):
            self.assertFalse(listener.start())
            self.assertFalse(listener.tap_ready)
            self.assertEqual(listener.tap_state, "stale_permission")
            listener.stop()

    def test_event_tap_timeout_budget_escalates_to_revoked(self):
        from core.client.shortcut import macos_listener

        listener = macos_listener.MacOSEventTapListener({"fn": False}, lambda *_: None)
        listener._tap = object()
        listener._run_loop = object()
        listener.tap_ready = True
        listener.tap_state = "ready"
        fake_quartz = SimpleNamespace(
            kCGEventTapDisabledByTimeout=0xFFFFFFFE,
            kCGEventTapDisabledByUserInput=0xFFFFFFFF,
            CGEventTapEnable=Mock(),
            CFRunLoopStop=Mock(),
        )
        with self.assertLogs("client", level="WARNING"):
            for _ in range(3):
                listener._handle_tap_disabled(fake_quartz, fake_quartz.kCGEventTapDisabledByTimeout)
            self.assertEqual(listener.tap_state, "ready")
            listener._handle_tap_disabled(fake_quartz, fake_quartz.kCGEventTapDisabledByTimeout)
        self.assertEqual(listener.tap_state, "revoked")
        self.assertFalse(listener.tap_ready)
        fake_quartz.CFRunLoopStop.assert_called_once()

    def test_server_port_precheck_aborts_before_loading_models(self):
        from core.server.app import CapsWriterServer

        srv = CapsWriterServer.__new__(CapsWriterServer)
        srv.is_alive = False
        srv.socket_manager = Mock()
        srv.socket_manager.check_port.return_value = False
        srv.process_manager = Mock()
        srv.tray_manager = Mock()
        with patch("core.server.app.console"), patch.object(sys, "argv", ["start_server.py"]):
            srv.start()
        srv.process_manager.start.assert_not_called()
        self.assertFalse(srv.is_alive)


class MacOSSafetyTest(unittest.TestCase):
    def test_timeout_cancels_active_task_even_when_listener_recovers(self):
        from core.client.shortcut.macos_listener import MacOSEventTapListener
        from core.client.shortcut.shortcut_manager import ShortcutManager
        from core.client.shortcut.task import ShortcutTask
        from core.client.state import ClientState

        app = SimpleNamespace(state=ClientState(recording=True), stream=Mock())
        task = ShortcutTask(app, SimpleNamespace(key="fn"))
        future = task.task = Mock()
        task.is_recording = True
        manager = ShortcutManager.__new__(ShortcutManager)
        manager.tasks = {"fn": task}
        listener = MacOSEventTapListener({"fn": False}, manager._on_macos_action)
        listener._tap = object()
        listener._state_machine.on_flags_changed(0x3F, 0x00800000)
        quartz = SimpleNamespace(kCGEventTapDisabledByTimeout=1, CGEventTapEnable=Mock())
        with self.assertLogs("client", level="WARNING"):
            listener._handle_tap_disabled(quartz, 1)
        listener._dispatcher.submit(lambda: None).result(timeout=2)
        self.assertFalse(app.state.recording)
        self.assertFalse(task.is_recording)
        future.cancel.assert_called_once()
        app.stream.stop_recording_session.assert_called_once()
        self.assertEqual(listener._state_machine.on_flags_changed(0x3F, 0), [])
        # 清空伪造的 _tap，避免 macOS 实机单测调用真实 Quartz.CGEventTapEnable(object(), False) 触发 SIGTRAP
        listener._tap = None
        listener.stop()

    @unittest.skipIf(sys.platform == "win32", "macOS 使用 POSIX 文件锁")
    def test_unlocked_and_reused_pid_are_ignored(self):
        from tempfile import TemporaryDirectory
        from macos import processes

        with TemporaryDirectory() as tmp, patch.object(processes.psutil, "Process") as lookup:
            path = Path(tmp) / "client.pid"
            path.write_text("34567")
            processes.stop_instance(path)
            lookup.assert_not_called()
            process = lookup.return_value
            process.pid = 34567
            process.create_time.return_value = 12
            process.exe.return_value = "/usr/bin/python3"
            process.uids.return_value.effective = processes.os.geteuid()
            with processes.claim_instance(path):
                self.assertIsNone(processes.claim_instance(path))
                process.create_time.return_value = 13
                processes.stop_instance(path)
                process.terminate.assert_not_called()
                process.kill.assert_not_called()
