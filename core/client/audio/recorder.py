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
    """跨录音块连续低通滤波，在松键时补齐滤波器尾部。"""

    _step = AudioStreamManager.SAMPLE_RATE // AudioFormat.SAMPLE_RATE
    _half = 10 * _step
    _kernel = np.sinc(np.arange(-_half, _half + 1) / _step) * np.kaiser(2 * _half + 1, 5)
    _kernel = (_kernel / _kernel.sum()).astype(np.float32)

    def __init__(self):
        self._pending = np.zeros(self._half, dtype=np.float32)

    def process(self, mono: np.ndarray, final: bool) -> np.ndarray:
        samples = np.concatenate((self._pending, mono))
        if final:
            samples = np.pad(samples, (0, self._half))
        if len(samples) < len(self._kernel):
            self._pending = samples
            return np.empty(0, dtype=np.float32)

        output = np.convolve(samples, self._kernel, mode="valid")[::self._step]
        self._pending = samples[len(output) * self._step:].copy()
        return output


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
        try:
            # 生成唯一任务 ID
            self.task_id = str(uuid.uuid1())
            logger.debug(f"创建录音任务，任务ID: {self.task_id}")

            self._start_time = 0.0
            self._duration = 0.0
            cache = []
            resampler = _MicResampler()
            self._file_manager = AudioFileManager() if Config.save_audio else None

            while task := await self.state.queue_in.get():
                self.state.queue_in.task_done()
                if task['type'] == 'begin':
                    self._start_time = task['time']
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
                            path, _ = self._file_manager.create(data.shape[1], self._start_time)
                            self.state.register_audio_file(self.task_id, path)
                        self._file_manager.write(data)
                    self._duration += len(data) / AudioStreamManager.SAMPLE_RATE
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
                asyncio.create_task(self._send_message(message))
                if final:
                    break

        except asyncio.CancelledError:
            # 录音被取消（短按时间过短 / 单击模式超时取消）。
            # 此时本会话的 begin 以及阈值前积攒的 data 可能还残留在全局
            # queue_in 中，而该队列由所有录音会话共用。若不清理，下一次
            # record_and_send() 会读到带旧 task_id 语义的脏数据，导致
            # 「前文丢失 / 旧结果混入」的串线问题。
            drained = 0
            while True:
                try:
                    self.state.queue_in.get_nowait()
                    self.state.queue_in.task_done()
                    drained += 1
                except asyncio.QueueEmpty:
                    break
            logger.debug(
                f"录音任务被取消，已排空队列残留 {drained} 条，任务ID: {self.task_id}"
            )
            raise

        except Exception as e:
            logger.error(f"录音任务错误: {e}", exc_info=True)
    
    def get_file_manager(self) -> Optional[AudioFileManager]:
        """获取当前的文件管理器"""
        return self._file_manager
