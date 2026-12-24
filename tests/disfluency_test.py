"""重复校正的边界与回退，无需模型文件。"""
import ctypes
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from core.server.worker import disfluency
from core.server.worker.disfluency import RepetitionCorrector, _candidates


class DisfluencyTest(TestCase):
    def setUp(self):
        self.corrector = RepetitionCorrector(Path("missing-model.gguf"), False)

    def test_no_model_for_protected_content(self):
        text = '不不不，非常非常重要，版本 1.1.1，逐一一列出，“我我”和 `x++`。'
        self.assertEqual(list(_candidates(text)), [])
        self.assertEqual(self.corrector.correct(text), text)
        self.assertFalse(self.corrector._unavailable)

    def test_only_delete_the_approved_occurrence(self):
        judge = self.corrector._judge = Mock()
        judge.prefer_shorter.side_effect = lambda original, edited: "看看" in edited
        self.assertEqual(self.corrector.correct("我，我想看看 403 路线"), "我想看看 403 路线")
        self.assertEqual(judge.prefer_shorter.call_count, 2)

    def test_failure_after_edit_returns_original(self):
        text = "我我需要检检查。"
        judge = self.corrector._judge = Mock()
        judge.prefer_shorter.side_effect = [True, RuntimeError("decode")]
        with self.assertLogs("server", level="WARNING"):
            self.assertEqual(self.corrector.correct(text), text)
        self.assertEqual(self.corrector.correct(text), text)

    def test_missing_model_does_not_change_output(self):
        with patch.object(Path, "is_file", return_value=False):
            self.assertEqual(self.corrector.correct("我我需要检查"), "我我需要检查")

    def test_8840u_preloads_once_only_with_free_memory(self):
        registry = MagicMock()
        registry.QueryValueEx.return_value = ("AMD Ryzen 7 PRO 8840U w/ Radeon 780M Graphics", 1)
        memory = SimpleNamespace(total=33585229824, available=7 * 2**30)
        with patch.dict(sys.modules, winreg=registry, psutil=Mock(virtual_memory=lambda: memory)), \
                patch.object(sys, "platform", "win32"), patch.object(Path, "is_file", return_value=True), \
                patch.object(disfluency, "_QwenJudge") as load, patch.object(disfluency, "console"):
            self.corrector.prepare("auto")
            load.assert_not_called()
            memory.available = 8 * 2**30
            self.corrector.prepare("auto")
            self.assertTrue(self.corrector.loaded)
            self.corrector.correct("我我想看看")
            load.assert_called_once()

    def test_failed_preload_keeps_dictation_available(self):
        with patch.object(Path, "is_file", return_value=True), patch.object(disfluency, "console"), \
                patch.object(disfluency, "_QwenJudge", side_effect=RuntimeError) as load, \
                self.assertLogs("server", level="WARNING"):
            self.corrector.prepare(True)
            self.assertEqual(self.corrector.correct("我我需要检查"), "我我需要检查")
            load.assert_called_once()

    def test_prefix_cache_excludes_previous_sentence(self):
        judge = disfluency._QwenJudge.__new__(disfluency._QwenJudge)
        judge.prefix, judge.suffix = [1, 2], [3]
        judge.model = Mock(eos_token=0)
        judge.model.tokenize.side_effect = lambda text, **kwargs: list(map(int, text))
        judge.context = Mock()
        judge.context.keep_prefix.return_value = False
        judge.prefix_cached = True
        judge._decode = Mock(return_value=True)
        llama = Mock()
        llama.llama_vocab_n_tokens.return_value = 10
        judge.context.get_logits_ith.return_value = (ctypes.c_float * 10)(*range(10))
        with patch.dict(sys.modules, {"core.server.engines.llama": Mock(llama=llama)}):
            judge.prefer_shorter("445", "45")
            judge.context.keep_prefix.assert_called_once_with(2)
            judge._decode.assert_called_with([4, 4, 5, 3, 4])
            judge.prefer_shorter("667", "67")
            judge._decode.assert_called_with([1, 2, 6, 6, 7, 3, 6])
