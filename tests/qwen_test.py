"""检查服务端送入 Qwen 的语音和文本，不加载模型权重。"""
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

with patch.dict(sys.modules, {"core.server.engines.llama": MagicMock()}):
    from core.server.engines.qwen_asr_gguf.asr_engine import QwenASREngine, QwenInternalEngine


class QwenTest(unittest.TestCase):
    def setUp(self):
        self.engine = QwenASREngine.__new__(QwenASREngine)
        self.engine.config = SimpleNamespace(chunk_size=80)
        core = self.engine.engine = QwenInternalEngine.__new__(QwenInternalEngine)
        core.model = SimpleNamespace(tokenize=lambda text: list(text.encode()), n_embd=1)
        core.embedding_table = np.arange(256, dtype=np.float32)[:, None]
        core.ID_IM_START, core.ID_IM_END = ord('['), ord(']')
        core.ID_AUDIO_START, core.ID_AUDIO_END = ord('<'), ord('>')
        core.ID_ASR_TEXT = ord('|')
        core.encoder = MagicMock()
        core.encoder.encode.return_value = (np.array([[ord('@')]]), 0)
        core._safe_decode = MagicMock(return_value=SimpleNamespace(text='OK'))

    def transcribe(self, **kwargs):
        stream = self.engine.create_stream()
        stream.accept_waveform(16000, np.zeros(16000))
        self.engine.decode_stream(stream, **kwargs)
        call = self.engine.engine._safe_decode.call_args
        prompt = call.args[0].astype(np.uint8).tobytes().decode()
        return prompt, call.kwargs['temperature']

    def test_auto_transcribes_without_language_or_background(self):
        prompt, temperature = self.transcribe(language='auto', context='')
        self.assertEqual(prompt, "[system\n]\n[user\n<@>]\n[assistant\n|")
        self.assertEqual(temperature, 0.0)

    def test_explicit_controls_are_preserved(self):
        prompt, temperature = self.transcribe(context='词表', language='chinese', temperature=0.4)
        self.assertEqual(prompt, "[system\n词表]\n[user\n<@>]\n[assistant\nlanguage Chinese|")
        self.assertEqual(temperature, 0.4)

    def test_retry_diagnostics_stay_out_of_dictation(self):
        engine = QwenInternalEngine.__new__(QwenInternalEngine)
        engine._decode = MagicMock(return_value=SimpleNamespace(is_aborted=True, text="原文"))
        with self.assertLogs("server", level="WARNING"):
            result = engine._safe_decode(None, "", 5, True, 0.0, streaming=False)
        self.assertEqual(result.text, "原文")
        self.assertEqual(engine._decode.call_count, 4)
        self.assertEqual(engine._decode.call_args_list[1].args[4], 0.3)
