"""检查服务端送入 Qwen 的语音和文本，不加载模型权重。"""
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.hotword.hot_phoneme import MatchResult
from core.server.engines.model_info import ModelInfo

import numpy as np

with patch.dict(sys.modules, {"core.server.engines.llama": MagicMock()}):
    from core.server.engines.qwen_asr_gguf.asr_engine import QwenASREngine, QwenInternalEngine


class ModelInfoTest(unittest.TestCase):
    def test_actual_layer_devices_override_offload_summary(self):
        info = ModelInfo(use_gpu=True)
        info.observe("load: using device Vulkan0 (AMD Radeon(TM) Graphics) (0000:03:00.0) - 8249 MiB free")
        info.observe("print_info: file type   = Q8_0")
        info.observe("load_tensors: layer   0 assigned to device Vulkan0, is_swa = 0")
        info.observe("load_tensors: layer   1 assigned to device CPU, is_swa = 0")
        info.observe("load_tensors: offloaded 2/2 layers to GPU")
        self.assertIn("Vulkan0 (AMD Radeon(TM) Graphics)", str(info))
        self.assertIn("Q8_0", str(info))
        self.assertIn("GPU 层数 1/2", str(info))


class QwenTest(unittest.TestCase):
    def setUp(self):
        self.engine = QwenASREngine.__new__(QwenASREngine)
        self.engine.config = SimpleNamespace(chunk_size=80, n_ctx=2048)
        core = self.engine.engine = QwenInternalEngine.__new__(QwenInternalEngine)
        core.model = SimpleNamespace(tokenize=lambda text: list(text.encode()), n_embd=1)
        core.embedding_table = np.arange(256, dtype=np.float32)[:, None]
        core.ID_IM_START, core.ID_IM_END = ord('['), ord(']')
        core.ID_AUDIO_START, core.ID_AUDIO_END = ord('<'), ord('>')
        core.ID_ASR_TEXT = ord('|')
        core.encoder = MagicMock()
        core.encoder.encode.return_value = (np.array([[ord('@')]]), 0)
        core._safe_decode = MagicMock(return_value=SimpleNamespace(text="OK", stable_tokens=[1], is_aborted=False))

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

    def test_review_reuses_audio_and_preserves_explicit_hints(self):
        core = self.engine.engine
        self.engine._hotwords = MagicMock()
        self.engine._hotwords.candidates.return_value = [MatchResult(0, 3, 1, "辛特拉")]
        core._safe_decode.return_value.text = "新特拉"
        core._decode = MagicMock(return_value=SimpleNamespace(text="辛特拉", is_aborted=False))
        stream = self.engine.create_stream()
        stream.accept_waveform(16000, np.zeros(16000))
        self.engine.decode_stream(stream, context="地名", language="chinese", hotword_threshold=.85)
        self.assertEqual(stream.result.text, "辛特拉")
        core.encoder.encode.assert_called_once()
        core._decode.assert_called_once()
        prompt = core._decode.call_args.args[0].astype(np.uint8).tobytes().decode()
        self.assertEqual(prompt, "[system\n地名\n辛特拉]\n[user\n<@>]\n[assistant\nlanguage Chinese|")

    def test_no_candidates_or_aborted_review_keeps_first_result(self):
        core = self.engine.engine
        self.engine._hotwords = MagicMock()
        self.engine._hotwords.candidates.side_effect = [[], [MatchResult(0, 2, 1, "好")]]
        core._decode = MagicMock(return_value=SimpleNamespace(text="好", is_aborted=True))
        stream = self.engine.create_stream()
        stream.accept_waveform(16000, np.zeros(16000))
        self.engine.decode_stream(stream, hotword_threshold=.85)
        core._decode.assert_not_called()
        self.engine.decode_stream(stream, hotword_threshold=.85)
        core._decode.assert_called_once()
        self.assertEqual(stream.result.text, "OK")
