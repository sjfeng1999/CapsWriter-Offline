"""重复校正的边界与回退，无需模型文件。"""
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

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
