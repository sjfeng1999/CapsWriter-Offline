"""整句校正的分数、录音复核及兼容边界。"""
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from core.server.engines.qwen_asr_gguf.hotwords import HotwordIndex, confirm_edit
from core.server.schema import Task
from core.server.worker.disfluency import DictationCorrector
from core.server.worker.pipeline import TaskPipeline
from core.server.worker.semantic import SemanticReview, _homophone, _term_span


class SemanticTest(TestCase):
    def test_batched_scores_and_cleanup(self):
        judge = SemanticReview.__new__(SemanticReview)
        judge.prefix, judge.suffix = [8], [9, 10]
        judge.prefix_cached = True
        judge.model = Mock()
        judge.model.tokenize.return_value = [1, 2, 3]
        judge.model.detokenize.return_value = "发到我的"
        judge.model.token_to_piece.return_value = "邮箱"
        judge.context = Mock()
        judge._decode = Mock(return_value=True)
        judge._logits = Mock(side_effect=[np.array([0, 1, 0, 0, 3]),
                                          np.array([0, 0, 1, 0, 9]),
                                          np.array([0, 0, 0, 2, 0])])
        with patch("core.server.worker.semantic._MAX_OUTPUTS", 2):
            self.assertEqual(judge.suggest("发到我的油箱。", False), [(4, 6, "邮箱")])
        self.assertEqual([c.args for c in judge._decode.call_args_list], [([1, 2, 3, 9, 10, 1], 2), ([2], 1)])
        judge.context.keep_prefix.assert_called_once_with(1)

    def test_homophones_only(self):
        self.assertTrue(_homophone("修改配制文件", 2, "配置"))
        self.assertFalse(_homophone("修改配制文件", 2, "删除"))
        self.assertFalse(_homophone("用他的", 1, "她"))
        self.assertFalse(_homophone("请查看文件", 1, "查找"))

    def test_term_needs_an_anchor_and_a_word_boundary(self):
        self.assertEqual(_term_span("我用酷达编程", 2, "CUDA编程"), (2, 4, "CUDA"))
        self.assertEqual(_term_span("显卡支持酷的加速", 4, "CUDA的加速"), (4, 6, "CUDA"))
        self.assertIsNone(_term_span("这个很酷的功能", 3, "CUDA加速"))
        self.assertIsNone(_term_span("切换到my_code分支", 6, "CUDA分支"))

    def test_hotword_exclusion_and_audio_agreement(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "hot.txt"
            path.write_text("CUDA ~~~ 天气", encoding="utf-8")
            index = HotwordIndex(path)
            index.candidates("酷达", .85)
            review = Mock(return_value="不使用 CUDA 编程。")
            confirm = partial(confirm_edit, index=index, review=review)
            self.assertFalse(confirm("天气酷达编程。", 2, 4, "CUDA", "天气酷达编程。"))
            self.assertFalse(confirm("不使用酷达编程。", 3, 5, "CUDA", "编程。"))
            review.assert_not_called()
            self.assertTrue(confirm("不使用酷达编程。", 3, 5, "CUDA", "不使用酷达编程。"))
            review.return_value = "使用 CUDA 编程。"
            self.assertFalse(confirm("不使用酷达编程。", 3, 5, "CUDA", "不使用酷达编程。"))

    def test_protected_spans_and_missing_audio(self):
        c = DictationCorrector(Path("unused"), False, semantics=True, repetitions=False)
        c._judge = Mock()
        c._semantic = Mock()
        text = "“油箱”不一酷达"
        c._semantic.suggest.return_value = [(6, 8, "CUDA"), (5, 6, "衣"), (4, 5, "布"), (1, 3, "邮箱")]
        self.assertEqual(c.correct(text), text)

    def test_semantic_failure_keeps_repetition_judge_and_weights(self):
        c = DictationCorrector(Path("unused"), False, semantics=True)
        with patch.object(Path, "is_file", return_value=True), patch("core.server.worker.disfluency.console"), \
                patch("core.server.worker.disfluency._QwenJudge") as load, \
                patch("core.server.worker.disfluency.SemanticReview") as semantic:
            semantic.return_value.suggest.side_effect = RuntimeError("decode")
            with self.assertLogs("server", level="WARNING"):
                self.assertEqual(c.correct("我我需要检查"), "我需要检查")
            semantic.assert_called_once_with(load.return_value.model)
            load.assert_called_once()

    def test_upgrade_corrects_only_final_microphone_text(self):
        recognizer = Mock(capabilities=[])
        stream = recognizer.create_stream.return_value
        stream.result = SimpleNamespace(text="我需要修改", tokens=[], timestamps=[])
        config = SimpleNamespace(model_type="qwen_asr", correct_repetitions=True, gpu_boost_enabled=False)
        with patch("core.server.worker.pipeline.Config", config), \
                patch("core.server.worker.pipeline.console"), \
                patch("core.server.worker.pipeline.DictationCorrector") as load:
            pipeline = TaskPipeline(recognizer)
            self.assertTrue(load.call_args.kwargs["semantics"])
            task = Task("mic", np.ones(1600, dtype=np.float32).tobytes(), 0, 0, "a", "ws", False, 0, 0)
            pipeline.process(task)
            task.is_final = True
            stream.result.text = "配制文件。"
            load.return_value.correct.return_value = "我需要修改配置文件。"
            self.assertEqual(pipeline.process(task).text, "我需要修改配置文件。")
            task.type, task.task_id = "file", "b"
            pipeline.process(task)
            load.return_value.correct.assert_called_once_with("我需要修改配制文件。", stream.confirm_edit)
            config.correct_repetitions = False
            self.assertIsNone(TaskPipeline(recognizer).corrector)
