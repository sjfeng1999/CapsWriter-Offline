# coding: utf-8
"""
音频录制模块

提供 AudioRecorder 类用于管理录音会话，包括开始录音、
发送音频数据到服务端、结束录音等功能。
"""

from __future__ import annotations

import asyncio
import base64
import uuid
from typing import TYPE_CHECKING, Optional

import numpy as np

from config_client import ClientConfig as Config
from core.client.state import console
from core.client.audio.file_manager import AudioFileManager
from core.client.connection import WebSocketManager
from core.constants import AudioFormat
from core.protocol import AudioMessage
from .stream import AudioStreamManager
from . import logger

if TYPE_CHECKING:
    from core.client.state import ClientState
    from core.client.app import CapsWriterClient


class _MicResampler:
    """跨块低通滤波后重采样，整数相位避免非整倍采样率发生累计漂移。"""

    def __init__(self, input_rate: int = AudioStreamManager.SAMPLE_RATE):
        self.input_rate = int(input_rate)
        self._phase = 0
        self._tail = np.empty(0, dtype=np.float32)
        if self.input_rate > AudioFormat.SAMPLE_RATE:
            ratio = self.input_rate / AudioFormat.SAMPLE_RATE
            self._half = int(np.ceil(10 * ratio))
            kernel = np.sinc(np.arange(-self._half, self._half + 1) / ratio)
            kernel *= np.kaiser(len(kernel), 5)
            self._kernel = (kernel / kernel.sum()).astype(np.float32)
            self._pending = np.zeros(self._half, dtype=np.float32)

    def process(self, mono: np.ndarray, final: bool) -> np.ndarray:
        rate = AudioFormat.SAMPLE_RATE
        if self.input_rate == rate:
            return mono.astype(np.float32, copy=False)

        if self.input_rate > rate:
            samples = np.concatenate((self._pending, mono))
            if final:
                samples = np.pad(samples, (0, self._half))
            if len(samples) < len(self._kernel):
                self._pending = samples
                return np.empty(0, dtype=np.float32)
            mono = np.convolve(samples, self._kernel, mode="valid")
            self._pending = samples[len(mono):].copy()

        samples = np.concatenate((self._tail, mono))
        if not len(samples):
            return np.empty(0, dtype=np.float32)
        stop = len(samples) * rate if final else (len(samples) - 1) * rate + 1
        positions = np.arange(self._phase, stop, self.input_rate, dtype=np.int64)
        idx, rem = np.divmod(positions, rate)
        frac = rem.astype(np.float32) / rate
        result = samples[idx] * (1 - frac) + samples[np.minimum(idx + 1, len(samples) - 1)] * frac

        next_pos = self._phase + len(positions) * self.input_rate
        consumed = min(next_pos // rate, len(samples))
        self._tail = samples[consumed:].copy()
        self._phase = next_pos - consumed * rate
        return result.astype(np.float32, copy=False)


class AudioRecorder:
    """
    音频录制器
    
    管理一次完整的录音会话，包括：
    - 从音频流接收数据
    - 可选地保存到本地文件
    - 将音频数据发送到识别服务端
    """
    
    def __init__(self, app: CapsWriterClient):
        """
        初始化录制器
        
        Args:
            app: 客户端 App 实例
        """
        self.app = app
        self._queue = app.state.queue_in
        self.task_id: Optional[str] = None
        self._file_manager: Optional[AudioFileManager] = None
        self._start_time: float = 0.0
        self._duration: float = 0.0

    @property
    def state(self) -> ClientState:
        """快捷访问状态单例"""
        return self.app.state

    @property
    def _ws_manager(self) -> WebSocketManager:
        """快捷访问桥接到 app.ws"""
        return self.app.ws
    
    async def _send_message(self, message: AudioMessage) -> None:
        """发送消息到服务端"""
        if not self._ws_manager.is_connected:
            if message.is_final:
                self.state.pop_audio_file(message.task_id)
                console.print('    服务端未连接，无法发送\n')
                logger.warning("服务端未连接，无法发送音频数据")
            return
        
        # 使用 WebSocketManager 发送协议消息
        success = await self._ws_manager.send(message)
        if not success and message.is_final:
            self.state.pop_audio_file(message.task_id)
            # 具体错误日志由 WebSocketManager 记录
    
    async def record_and_send(self) -> None:
        """
        录音并发送数据

        从队列中读取音频数据，保存到文件（如果启用），
        并发送到服务端进行识别。
        """
        sent_audio = False
        try:
            # 生成唯一任务 ID
            self.task_id = str(uuid.uuid1())
            logger.debug(f"创建录音任务，任务ID: {self.task_id}")

            self._start_time = 0.0
            self._duration = 0.0
            input_rate = AudioStreamManager.SAMPLE_RATE
            cache = []
            resampler = _MicResampler(input_rate)
            self._file_manager = AudioFileManager() if Config.save_audio else None

            while task := await self._queue.get():
                self._queue.task_done()
                if task['type'] == 'begin':
                    self._start_time = task['time']
                    input_rate = int(task.get('sample_rate') or AudioStreamManager.SAMPLE_RATE)
                    resampler = _MicResampler(input_rate)
                    continue

                final = task['type'] == 'finish'
                if not final:
                    cache.append(task['data'])
                    if task['time'] - self._start_time < Config.threshold:
                        continue

                if cache:
                    data = cache[0] if len(cache) == 1 else np.concatenate(cache)
                    cache.clear()
                    if self._file_manager:
                        if self._file_manager.file_path is None:
                            path, _ = self._file_manager.create(data.shape[1], self._start_time, input_rate)
                            self.state.register_audio_file(self.task_id, path)
                        self._file_manager.write(data)
                    self._duration += len(data) / input_rate
                    mono = data.mean(axis=1)
                else:
                    mono = np.empty(0, dtype=np.float32)

                audio = resampler.process(mono, final)
                if final:
                    if self._file_manager:
                        self._file_manager.finish()
                    console.print(f'任务标识：{self.task_id}')
                    console.print(f'    录音时长：{self._duration:.2f}s')
                    logger.info(f"录音任务完成，任务ID: {self.task_id}, 时长: {self._duration:.2f}s")

                message = AudioMessage(
                    task_id=self.task_id,
                    source='mic',
                    data=base64.b64encode(audio.tobytes()).decode('ascii'),
                    is_final=final,
                    time_start=self._start_time,
                    seg_duration=Config.mic_seg_duration,
                    seg_overlap=Config.mic_seg_overlap,
                    context=Config.context,
                    language=Config.language,
                )
                sent_audio = True
                await self._send_message(message)
                if final:
                    break

        except asyncio.CancelledError:
            if self._file_manager is not None:
                path = self._file_manager.finish()
                self.state.pop_audio_file(self.task_id)
                if path:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("取消录音后无法删除临时文件", exc_info=True)
            if sent_audio:
                await self._send_message(AudioMessage(
                    task_id=self.task_id, source="mic", data="", is_final=False,
                    time_start=self._start_time, cancelled=True,
                ))
            raise

        except Exception as e:
            logger.error(f"录音任务错误: {e}", exc_info=True)
    
    def get_file_manager(self) -> Optional[AudioFileManager]:
        """获取当前的文件管理器"""
        return self._file_manager
