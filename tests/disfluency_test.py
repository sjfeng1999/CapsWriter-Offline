"""听写校正器生命周期、统一内存预加载与回退边界测试，无需模型文件。"""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from core.server.worker import disfluency
from core.server.worker.disfluency import DictationCorrector
from core.server.worker.qwen_prompt import CachedPrompt


class DisfluencyTest(TestCase):
    def setUp(self):
        self.corrector = DictationCorrector(Path("missing-model.gguf"), False)

    def test_non_han_or_single_char_skips_model(self):
        self.assertEqual(self.corrector.correct("OK"), "OK")
        self.assertEqual(self.corrector.correct("好"), "好")
        self.assertFalse(self.corrector.loaded)
        self.assertFalse(self.corrector.last_handled_numbers)

    def test_missing_model_keeps_original_and_marks_fallback(self):
        with patch.object(Path, "is_file", return_value=False), patch.object(disfluency, "console"):
            self.assertEqual(self.corrector.correct("我我需要检查"), "我我需要检查")
            self.assertTrue(self.corrector._unavailable)
            self.assertFalse(self.corrector.last_handled_numbers)

    def test_runtime_decode_error_returns_original_without_disabling_model(self):
        editor = self.corrector._editor = Mock()
        editor.edit.side_effect = [RuntimeError("decode"), "我想看看。"]
        with self.assertLogs("server", level="WARNING"):
            self.assertEqual(self.corrector.correct("我我想看看。"), "我我想看看。")
        self.assertFalse(self.corrector.last_handled_numbers)
        self.assertEqual(self.corrector.correct("我我想看看。"), "我想看看。")
        self.assertTrue(self.corrector.last_handled_numbers)

    def test_8840u_preloads_once_only_with_free_memory(self):
        registry = MagicMock()
        registry.QueryValueEx.return_value = ("AMD Ryzen 7 PRO 8840U w/ Radeon 780M Graphics", 1)
        memory = SimpleNamespace(total=33585229824, available=7 * 2**30)
        with patch.dict(sys.modules, winreg=registry, psutil=Mock(virtual_memory=lambda: memory)), \
                patch.object(sys, "platform", "win32"), patch.object(Path, "is_file", return_value=True), \
                patch.object(disfluency, "_load_editor") as load, patch.object(disfluency, "console"):
            load.return_value.edit.return_value = "我想看看"
            self.corrector.prepare("auto")
            load.assert_not_called()
            memory.available = 8 * 2**30
            self.corrector.prepare("auto")
            self.assertTrue(self.corrector.loaded)
            self.assertEqual(self.corrector.correct("我我想看看"), "我想看看")
            load.assert_called_once()

    def test_failed_preload_keeps_dictation_available(self):
        with patch.object(Path, "is_file", return_value=True), patch.object(disfluency, "console"), \
                patch.object(disfluency, "_load_editor", side_effect=RuntimeError) as load, \
                self.assertLogs("server", level="WARNING"):
            self.corrector.prepare(True)
            self.assertEqual(self.corrector.correct("我我需要检查"), "我我需要检查")
            self.assertFalse(self.corrector.last_handled_numbers)
            load.assert_called_once()

    def test_prefix_cache_restore_marks_uncached_when_keep_prefix_fails(self):
        prompt = CachedPrompt.__new__(CachedPrompt)
        prompt.prefix = [1, 2]
        prompt.prefix_cached = True
        prompt.context = Mock()
        prompt.context.keep_prefix.return_value = False
        prompt._restore()
        prompt.context.keep_prefix.assert_called_once_with(2)
        self.assertFalse(prompt.prefix_cached)
