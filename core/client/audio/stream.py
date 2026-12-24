# coding: utf-8
"""
音频流管理模块

提供 AudioStreamManager 类用于管理音频输入流，包括流的创建、
按需开关（macOS）、设备选择、采样率回退、重启与安全关闭。
"""

from __future__ import annotations

import sys
import time
import threading
from typing import TYPE_CHECKING, List, Optional, Tuple

import numpy as np
import sounddevice as sd

from config_client import ClientConfig as Config
from core.client.state import console
from . import logger

if TYPE_CHECKING:
    from core.client.state import ClientState
    from ..app import CapsWriterClient


class AudioStreamManager:
    """
    音频流管理器

    负责管理音频输入流的生命周期：
    - Windows 默认常驻开流；macOS 默认按需开流（长按才打开，松开即关闭），
      避免空闲时常亮橙色麦克风指示灯或把蓝牙耳机拉入低音质通话模式。
    - 优先 48 kHz（适配 3:1 低通降采样）；若设备不支持（如部分蓝牙 HFP 麦克风），
      自动回退到设备默认采样率并透传给 AudioRecorder 重采样。
    """

    SAMPLE_RATE = 48000
    BLOCK_DURATION = 0.05  # 50ms
    CLOSE_TIMEOUT = 1.0
    CALLBACK_STOP_TIMEOUT = 0.12

    def __init__(self, app: CapsWriterClient):
        self.app = app
        self._channels = 1
        self.sample_rate: int = self.SAMPLE_RATE
        self._running = False
        self._session_count = 0
        self._lock = threading.RLock()
        self._stop_requested = threading.Event()
        self._stream_finished = threading.Event()
        self._device_pref: str = getattr(Config, 'macos_mic_device', 'default') if sys.platform == 'darwin' else 'default'
        self._active_device_name: str = ''

    @property
    def state(self) -> ClientState:
        return self.app.state

    @property
    def device_preference(self) -> str:
        return self._device_pref

    @property
    def active_device_name(self) -> str:
        return self._active_device_name

    def should_start_immediately(self) -> bool:
        """Windows 常驻开流；macOS 默认按需开流（可通过 macos_open_stream_on_demand 关闭）。"""
        if sys.platform != 'darwin':
            return True
        return not getattr(Config, 'macos_open_stream_on_demand', True)

    def set_device_preference(self, pref: str) -> None:
        """动态切换麦克风偏好（'default' / 'builtin' / 设备名），立即对下次或当前流生效。"""
        with self._lock:
            self._device_pref = pref or 'default'
            Config.macos_mic_device = self._device_pref
            if self.state.stream is not None:
                self.reopen()

    @staticmethod
    def list_input_devices() -> List[Tuple[int, str]]:
        """返回可用输入设备列表 [(index, name), ...]。"""
        devices: List[Tuple[int, str]] = []
        try:
            for idx, dev in enumerate(sd.query_devices()):
                if dev.get('max_input_channels', 0) > 0:
                    devices.append((idx, str(dev.get('name', f'Device {idx}'))))
        except Exception as exc:
            logger.warning(f"枚举音频输入设备失败: {exc}")
        return devices

    @staticmethod
    def _find_builtin_device() -> Optional[int]:
        try:
            for idx, dev in enumerate(sd.query_devices()):
                if dev.get('max_input_channels', 0) <= 0:
                    continue
                name = str(dev.get('name', ''))
                if (
                    '内建' in name
                    or 'Built-in' in name
                    or ('MacBook' in name and ('麦克风' in name or 'Microphone' in name))
                ):
                    return idx
        except Exception:
            pass
        return None

    def _resolve_device(self) -> Tuple[Optional[int], dict]:
        """根据偏好解析输入设备索引与设备信息字典。"""
        pref = self._device_pref
        chosen_idx: Optional[int] = None

        if sys.platform == 'darwin' and pref and pref != 'default':
            if pref == 'builtin':
                chosen_idx = self._find_builtin_device()
            else:
                for idx, name in self.list_input_devices():
                    if pref.lower() in name.lower():
                        chosen_idx = idx
                        break

        if chosen_idx is not None:
            return chosen_idx, sd.query_devices(chosen_idx)
        return None, sd.query_devices(kind='input')

    def _audio_callback(
        self,
        indata: np.ndarray,
        frames: int,
        time_info,
        status: sd.CallbackFlags
    ) -> None:
        if self._stop_requested.is_set():
            raise sd.CallbackAbort

        queue = self.state.queue_in
        if not self.state.recording:
            return

        import asyncio

        if self.app.loop and queue:
            asyncio.run_coroutine_threadsafe(
                queue.put({
                    'type': 'data',
                    'time': time.time(),
                    'data': indata.copy(),
                }),
                self.app.loop
            )

    def _on_stream_finished(self) -> None:
        self._stream_finished.set()
        if self._stop_requested.is_set() or not self._running:
            return
        if not threading.main_thread().is_alive():
            return
        # 绝不在 PortAudio 原生回调栈内重入 close/reopen，转到独立线程恢复
        finished_ref = self._stream_finished

        def _recover():
            with self._lock:
                if finished_ref is not self._stream_finished or not self._running or self._stop_requested.is_set():
                    return
                logger.info("音频流意外结束，正在尝试重启...")
                self.reopen()

        threading.Thread(target=_recover, daemon=True, name="AudioStreamRecovery").start()

    def start_recording_session(self) -> bool:
        """按需开流模式下，为当前录音会话确保输入流已打开。"""
        with self._lock:
            if self.state.stream is None:
                stream = self.start()
                if stream is None and sys.platform == 'darwin':
                    # 设备热插拔（如耳机连接/断开）可能使 PortAudio 缓存失效，刷新后重试一次
                    self._refresh_portaudio()
                    stream = self.start()
                if stream is None:
                    return False
            self._session_count += 1
            return True

    def stop_recording_session(self) -> None:
        """录音会话结束；若处于按需开流模式且无其他会话，立即关闭输入流。"""
        with self._lock:
            if self._session_count > 0:
                self._session_count -= 1
            if not self.should_start_immediately() and self._session_count == 0 and self.state.stream is not None:
                self.stop()

    def _open_stream(self, device_idx: Optional[int], sample_rate: int, channels: int) -> sd.InputStream:
        self._stop_requested.clear()
        self._stream_finished = threading.Event()
        stream = sd.InputStream(
            samplerate=sample_rate,
            blocksize=int(self.BLOCK_DURATION * sample_rate),
            device=device_idx,
            dtype="float32",
            channels=channels,
            callback=self._audio_callback,
            finished_callback=self._on_stream_finished,
        )
        stream.start()
        return stream

    def start(self) -> Optional[sd.InputStream]:
        """启动音频输入流。"""
        with self._lock:
            if self._running and self.state.stream is not None:
                logger.debug("音频流已在运行，跳过启动")
                return self.state.stream

            try:
                device_idx, device = self._resolve_device()
                self._channels = max(1, min(2, int(device['max_input_channels'])))
                device_name = str(device.get('name', '未知设备'))
                default_sr = int(round(float(device.get('default_samplerate') or self.SAMPLE_RATE)))
                if device_name != self._active_device_name:
                    console.print(
                        f'使用音频设备：[italic]{device_name}，声道数：{self._channels}',
                        end='\n\n'
                    )
                    self._active_device_name = device_name
                logger.info(f"找到音频设备: {device_name}, 声道数: {self._channels}, 默认采样率: {default_sr}")
            except UnicodeDecodeError:
                device_idx = None
                default_sr = self.SAMPLE_RATE
                logger.warning("无法获取音频设备名称（编码问题）")
            except sd.PortAudioError:
                logger.error("未找到麦克风设备")
                if sys.platform == 'win32' and sys.stdin and sys.stdin.isatty():
                    input('按回车键退出')
                    sys.exit(1)
                return None

            rates_to_try = [self.SAMPLE_RATE]
            if default_sr > 0 and default_sr not in rates_to_try:
                rates_to_try.append(default_sr)
            if 16000 not in rates_to_try:
                rates_to_try.append(16000)

            last_err: Optional[Exception] = None
            for sr in rates_to_try:
                try:
                    stream = self._open_stream(device_idx, sr, self._channels)
                    self.sample_rate = sr
                    self.state.stream = stream
                    self._running = True
                    logger.debug(f"音频流已启动: 采样率={sr}, 块大小={int(self.BLOCK_DURATION * sr)}")
                    return stream
                except sd.PortAudioError as exc:
                    last_err = exc
                    logger.debug(f"以 {sr} Hz 打开音频流失败，尝试回退采样率: {exc}")
                except Exception as exc:
                    last_err = exc
                    break

            logger.error(f"创建音频流失败: {last_err}", exc_info=True)
            if last_err and '-9999' in str(last_err) and sys.platform == 'win32':
                console.print("""
[bold red]检测到麦克风被占用或权限异常（错误码 -9999）[/bold red]
请尝试以下解决方案：

  1. 设置 > 隐私和安全性 > 麦克风，将「允许桌面应用访问麦克风」打开
  2. 状态栏右下角音量图标 > 右键菜单 > 声音 > 麦克风的属性，关闭「允许应用程序独占控制该设备」
  3. 状态栏右下角音量图标 > 右键菜单 > 声音 > 麦克风的属性，关闭「增强效果」
""")
            elif sys.platform == 'darwin':
                console.print(
                    "[bold red]无法打开 macOS 麦克风输入流，请检查「系统设置 → 隐私与安全性 → 麦克风」权限。[/bold red]"
                )
            return None

    def stop(self) -> None:
        """安全停止音频流（防止 CoreAudio 关闭阻塞）。"""
        with self._lock:
            stream = self.state.stream
            self._running = False
            self.state.stream = None
            if stream is None:
                return

            self._stop_requested.set()
            finished = self._stream_finished

        # 先给回调短暂时间通过 CallbackAbort 自然退出
        finished.wait(timeout=self.CALLBACK_STOP_TIMEOUT)

        def _close_stream():
            try:
                stream.close()
                logger.debug("音频流已停止")
            except Exception as exc:
                logger.debug(f"停止音频流时发生错误: {exc}")

        closer = threading.Thread(target=_close_stream, daemon=True, name="AudioStreamClose")
        closer.start()
        closer.join(timeout=self.CLOSE_TIMEOUT)
        if closer.is_alive():
            logger.warning("关闭音频流超时，已在后台继续释放")

    def _refresh_portaudio(self) -> None:
        """刷新 PortAudio 设备缓存。macOS 上禁止 dlclose 动态库以免崩溃。"""
        try:
            sd._terminate()
            if sys.platform == 'win32':
                sd._ffi.dlclose(sd._lib)
                sd._lib = sd._ffi.dlopen(sd._libname)
            sd._initialize()
        except Exception as exc:
            logger.warning(f"重载 PortAudio 时发生警告: {exc}")

    def reopen(self) -> Optional[sd.InputStream]:
        """重新初始化音频设备列表，并按需重启输入流。"""
        with self._lock:
            logger.info("正在重启音频流...")
            had_active = self._session_count > 0 or self.should_start_immediately()
            self.stop()
            self._refresh_portaudio()
            time.sleep(0.1)
            if had_active:
                return self.start()
            return None
