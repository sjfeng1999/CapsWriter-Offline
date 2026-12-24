"""麦克风音频回归检查，无需声卡或桌面。"""
import asyncio
import base64
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np

from config_client import ClientConfig

with patch.dict(sys.modules, {"sounddevice": MagicMock(), "core.client.app": MagicMock()}):
    from core.client.audio import recorder


class DictationTest(unittest.IsolatedAsyncioTestCase):
    async def record(self, blocks, save=False):
        state = SimpleNamespace(queue_in=asyncio.Queue(), register_audio_file=MagicMock())
        ws = SimpleNamespace(is_connected=True, send=AsyncMock(return_value=True))
        mic = recorder.AudioRecorder(SimpleNamespace(state=state, ws=ws))
        state.queue_in.put_nowait(dict(type="begin", time=0.0))
        for i, block in enumerate(blocks):
            state.queue_in.put_nowait(dict(type="data", time=(i + 1) * 0.05, data=block))
        state.queue_in.put_nowait(dict(type="finish"))
        with patch.multiple(ClientConfig, threshold=0.3, save_audio=save), \
                patch.object(recorder, 'AudioFileManager') as files:
            def create(channels, timestamp, sample_rate):
                files.return_value.file_path = "mic.wav"
                return "mic.wav", None

            files.return_value.file_path = None
            files.return_value.create.side_effect = create
            await mic.record_and_send()
            await asyncio.sleep(0)
        messages = [call.args[0] for call in ws.send.await_args_list]
        self.assertEqual([m.is_final for m in messages], [False] * (len(messages) - 1) + [True])
        if save:
            saved = np.concatenate([call.args[0] for call in files.return_value.write.call_args_list])
            np.testing.assert_array_equal(saved, np.concatenate(blocks))
            files.return_value.create.assert_called_once_with(1, 0.0, 48000)
            files.return_value.finish.assert_called_once()
        return np.frombuffer(b''.join(base64.b64decode(m.data) for m in messages), np.float32)

    async def test_no_gap_at_threshold(self):
        blocks = [np.full((2400, 1), i / 10, np.float32) for i in range(8)]
        audio = await self.record(blocks, save=True)
        self.assertEqual(len(audio), 6400)
        np.testing.assert_allclose(audio[400::800], np.arange(8) / 10, atol=1e-6)

    async def test_finish_with_only_cached_audio(self):
        audio = await self.record([np.ones((2400, 1), np.float32)], save=True)
        self.assertEqual(len(audio), 800)

    async def test_filter_before_downsampling(self):
        t = np.arange(48000) / 48000
        speech = np.sin(2 * np.pi * 1000 * t)
        noise = np.sin(2 * np.pi * 12000 * t)
        stereo = np.column_stack((speech, noise)).astype(np.float32)
        audio = await self.record(np.split(stereo, 20))
        np.testing.assert_allclose(audio[20:-20], speech[::3][20:-20] / 2, atol=0.003)


class LevelTest(unittest.TestCase):
    def test_mic_levels_and_file_passthrough(self):
        from core.server.schema import Task, Result
        from core.server.worker.audio import process_audio_task

        raw = np.repeat(np.array([0.2, 0.02, 0.0], np.float32), [16000, 16000, 8000])
        task = Task("mic", raw.tobytes(), 0, 0, "test", "socket", True, 0, 0)
        audio = process_audio_task(task, Result("test", "socket", "mic"))
        self.assertEqual(audio.dtype, np.float32)
        self.assertEqual(len(audio), len(raw))
        np.testing.assert_allclose(audio[[8000, 24000, -1]], [0.2, 0.08, 0.0])
        task.type = "file"
        original = process_audio_task(task, Result("test", "socket", "file"))
        np.testing.assert_array_equal(original, raw)


class CancellationTest(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_and_new_recording_do_not_share_audio(self):
        from core.server.connection.ws_recv import AudioCache, message_handler
        from core.protocol import AudioMessage
        import json
        from queue import Queue

        cache = AudioCache()
        server = SimpleNamespace(state=SimpleNamespace(queue_in=Queue()))
        socket = SimpleNamespace(id="connection")

        async def send(message):
            await message_handler(socket, AudioMessage.from_dict(json.loads(message.to_json())), cache, server)
            return True

        state = SimpleNamespace(queue_in=asyncio.Queue())
        app = SimpleNamespace(state=state, ws=SimpleNamespace(is_connected=True, send=send))
        with patch("core.server.connection.ws_recv.status_mic"), patch.object(ClientConfig, "save_audio", False):
            for value in (0.125, 0.25):
                state.queue_in = asyncio.Queue()
                task = asyncio.create_task(recorder.AudioRecorder(app).record_and_send())
                state.queue_in.put_nowait(dict(type="begin", time=0., sample_rate=16000))
                state.queue_in.put_nowait(dict(type="data", time=0.4, data=np.full((6400, 1), value, np.float32)))
                await asyncio.sleep(0)
                self.assertAlmostEqual(cache.duration, 0.4)
                if value == 0.125:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    self.assertEqual(cache.duration, 0)
                else:
                    state.queue_in.put_nowait(dict(type="finish"))
                    await task
            result = server.state.queue_in.get_nowait()
            np.testing.assert_array_equal(np.frombuffer(result.data, np.float32), np.full(6400, 0.25))
            self.assertTrue(server.state.queue_in.empty())

    async def test_missing_cancel_and_late_cancel_after_segmentation(self):
        from queue import Queue
        from core.protocol import AudioMessage
        from core.server.connection.ws_recv import AudioCache, message_handler
        from core.server.worker.task_handler import TaskBuffer
        from core.server.state import WorkerState

        cache = AudioCache()
        queue = Queue()
        server = SimpleNamespace(state=SimpleNamespace(queue_in=queue))
        socket = SimpleNamespace(id="connection")

        async def send(task_id, payload=b"", final=False, cancelled=False):
            msg = AudioMessage(task_id, "mic", base64.b64encode(payload).decode(), final, 0,
                               seg_duration=1, seg_overlap=0, cancelled=cancelled)
            await message_handler(socket, msg, cache, server)

        with patch("core.server.connection.ws_recv.status_mic"):
            await send("old", bytes(65000))
            await send("new", b"new audio")
            await send("old", cancelled=True)
            await send("new", final=True)
        state = WorkerState()
        buffer = TaskBuffer(state)
        while not queue.empty():
            buffer.enqueue(queue.get_nowait())
        self.assertNotIn("old", state.sessions)
        self.assertEqual(buffer.pop().data, b"new audio")
        self.assertTrue(buffer.is_empty)
