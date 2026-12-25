"""统一听写整理器的草稿校验解码、输出契约护栏及管线集成边界。"""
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
from core.server.worker.semantic import DictationEditor, apply_guards


def _make_stub_editor(vocab_size=20, eos=0):
    editor = DictationEditor.__new__(DictationEditor)
    editor.prefix = [10, 11]
    editor.suffix = [12]
    editor._open_tag = [13]
    editor._close_tag = [14]
    editor.prefix_cached = True
    editor.model = Mock(eos_token=eos)
    editor.context = Mock()
    editor.context.keep_prefix.return_value = True
    editor._restore = Mock()
    return editor, vocab_size


def _one_hot(token, vocab_size=20):
    arr = np.zeros(vocab_size, dtype=np.float32)
    arr[token] = 5.0
    return arr


class SemanticTest(TestCase):
    def test_draft_verify_accepts_unchanged_text_in_single_pass(self):
        editor, vocab = _make_stub_editor()
        editor.model.tokenize.return_value = [1, 2, 3]
        editor.model.detokenize.return_value = "二次矫正"
        editor._decode = Mock(return_value=True)
        # 预测依次命中 draft [1, 2, 3] 并以 EOS (0) 结束
        editor._logits = Mock(side_effect=[_one_hot(t, vocab) for t in (1, 2, 3, 0)])

        self.assertEqual(editor.edit("二次矫正"), "二次矫正")
        editor._decode.assert_called_once_with([13, 1, 2, 3, 14, 12, 1, 2, 3], 4)
        editor.context.keep_prefix.assert_not_called()
        editor._restore.assert_called_once()

    def test_draft_verify_rewinds_on_mismatch_and_resyncs_tail(self):
        editor, vocab = _make_stub_editor()
        # 原文 tokens: [1, 2, 3, 4, 5]，模型在位置 1 将 2 改为 9，随后重对齐到 [3, 4, 5]
        editor.model.tokenize.return_value = [1, 2, 3, 4, 5]
        editor.model.detokenize.side_effect = lambda toks: ",".join(map(str, toks))
        editor._decode = Mock(return_value=True)
        editor._logits = Mock(side_effect=[
            # Pass 1: 位置 0 命中 1，位置 1 预测 9 (!= 2)
            _one_hot(1, vocab), _one_hot(9, vocab),
            # Step on pending=9 -> 预测 3 (与原句位置 2 对齐)
            _one_hot(3, vocab),
            # Resync draft [4, 5] with prefix [3] -> 命中 4, 5, EOS
            _one_hot(4, vocab), _one_hot(5, vocab), _one_hot(0, vocab),
        ])

        self.assertEqual(editor.edit("1,2,3,4,5"), "1,9,3,4,5")
        # prefix(2) + user+suffix(8) + accepted(1) = 11
        editor.context.keep_prefix.assert_called_once_with(11)
        self.assertEqual(
            [c.args for c in editor._decode.call_args_list],
            [
                ([13, 1, 2, 3, 4, 5, 14, 12, 1, 2, 3, 4, 5], 6),
                ([9], 1),
                ([3, 4, 5], 3),
            ],
        )

    def test_guards_block_answering_and_protect_quotes_and_clauses(self):
        # 把问句当问答回复时回退原文
        self.assertEqual(apply_guards("为什么天空是蓝色的？", "因为光的瑞利散射。"), "为什么天空是蓝色的？")
        self.assertEqual(apply_guards("一加一等于几？", "等于2。"), "一加一等于几？")
        self.assertEqual(apply_guards("写个脚本", "好的，以下是脚本：\nprint(1)"), "写个脚本")
        # 引号与代码片段原样保护，且不误删长非重复子句
        self.assertEqual(
            apply_guards("“我我想看看”和 `x++` 不要改动。", "“我想看看”和 `x++`"),
            "“我我想看看”和 `x++` 不要改动。",
        )
        # 正常短口吃重复删除（含三连卡壳）与纯数字改写均放行，保护否定词/叠词
        self.assertEqual(apply_guards("我我想看看。", "我想看看。"), "我想看看。")
        self.assertEqual(apply_guards("我我我想看看。", "我想看看。"), "我想看看。")
        self.assertEqual(apply_guards("不不不行，哈哈哈。", "不行，哈。"), "不不不行，哈哈哈。")
        self.assertEqual(apply_guards("百分之三十五", "35%"), "35%")
        self.assertEqual(apply_guards("帮我写拍森", "帮我写Python"), "帮我写拍森")

    def test_guards_confirm_english_terms_but_not_numeral_formats(self):
        confirm = Mock(side_effect=lambda text, s, e, word: word == "Python")
        out = apply_guards(
            "用拍森和酷达测了三次，成功率百分之三十五。",
            "用Python和CUDA测了3次，成功率35%。",
            confirm=confirm,
        )
        # Python 通过复核，CUDA 被拒回退为 酷达，数字改写不走 confirm
        self.assertEqual(out, "用Python和酷达测了3次，成功率35%。")
        self.assertEqual([c.args[3] for c in confirm.call_args_list], ["Python", "CUDA"])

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

    def test_pipeline_skips_regex_itn_only_when_model_handled_numbers(self):
        recognizer = Mock(capabilities=[])
        stream = recognizer.create_stream.return_value
        stream.result = SimpleNamespace(text="当前是二次矫正，用Python测试。", tokens=[], timestamps=[])
        config = SimpleNamespace(
            model_type="qwen_asr",
            correct_repetitions=True,
            correct_semantics=True,
            format_num=True,
            format_spell=True,
            gpu_boost_enabled=False,
        )
        with patch("core.server.worker.pipeline.Config", config), \
                patch("core.server.formatter.text_formatter.Config", config), \
                patch("core.server.worker.pipeline.console"), \
                patch("core.server.worker.pipeline.DictationCorrector") as load:
            corrector = load.return_value
            corrector.correct.return_value = "当前是二次矫正，用Python测试。"
            corrector.last_handled_numbers = True

            pipeline = TaskPipeline(recognizer)
            task = Task("mic", np.ones(1600, dtype=np.float32).tobytes(), 0, 0, "a", "ws", True, 0, 0)
            out = pipeline.process(task)
            # 模型接管数字后保留「二次矫正」，同时仍保留中英空格调整
            self.assertEqual(out.text, "当前是二次矫正，用 Python 测试。")
            corrector.correct.assert_called_once_with("当前是二次矫正，用Python测试。", stream.confirm_edit)

            # 文件转写任务仍走规则 ITN 回退
            task_file = Task("file", np.ones(1600, dtype=np.float32).tobytes(), 0, 0, "b", "ws", True, 0, 0)
            out_file = pipeline.process(task_file)
            self.assertIn("2次矫正", out_file.text)

            # 校正模型未生效时麦克风任务也回退规则 ITN
            corrector.last_handled_numbers = False
            task_fallback = Task("mic", np.ones(1600, dtype=np.float32).tobytes(), 0, 0, "c", "ws", True, 0, 0)
            out_fallback = pipeline.process(task_fallback)
            self.assertIn("2次矫正", out_fallback.text)

    def test_semantic_changes_require_evidence_and_cannot_reverse_intent(self):
        deny = Mock(return_value=False)
        source = "我不需要code加速，请启用AMDGPU。"
        proposal = "我需要CUDA加速，请弃用AMD GPU。"
        self.assertEqual(apply_guards(source, proposal, deny), source)
        deny.assert_called_once_with(source, 4, 8, "CUDA")
        self.assertEqual(apply_guards("应该发布。", "不应该发布。"), "应该发布。")
        self.assertEqual(apply_guards("我要修改配制文件。", "我要修改配置文件。"), "我要修改配置文件。")

    def test_number_equivalence_keeps_sign_precision_and_identifiers(self):
        source = "一亿零三万零五元，负零点零一，编号零零三，百分之三十五，两点一刻。"
        bad = "100030500元，0.01，编号3，35%，2点15分。"
        self.assertEqual(apply_guards(source, bad), "一亿零三万零五元，负零点零一，编号零零三，35%，2点15分。")
        good = "100030005元，-0.01，编号003，35%，2点15分。"
        self.assertEqual(apply_guards(source, good), good)
        # 混合大数单位、零下负温、分数、无“分”时刻、逐位小数保护与带符号英文技术词（经音频确认）
        extra = "二十万元，零下五度，三分之二，上午十点二十，圆周率三点一四，用西夏普开发。"
        extra_good = "20万元，-5度，2/3，上午10:20，圆周率3.14，用C#开发。"
        self.assertEqual(apply_guards(extra, extra_good, confirm=lambda *_: True), extra_good)
        extra_bad = "2万元，5度，3/2，上午10:25，圆周率3:14，用C#开发。"
        self.assertEqual(apply_guards(extra, extra_bad, confirm=lambda *_: False), extra)

    def test_switches_and_intentional_repetitions(self):
        text = "我我先想想，这个配制文件非常非常重要，测了三次。"
        proposal = "我先想，这个配置文件非常重要，测了3次。"
        self.assertEqual(apply_guards(text, proposal, repetitions=False),
                         "我我先想想，这个配置文件非常非常重要，测了3次。")
        self.assertEqual(apply_guards(text, proposal, semantics=False, format_numbers=False),
                         "我先想想，这个配制文件非常非常重要，测了三次。")

    def test_context_overflow_does_not_claim_number_formatting(self):
        editor, _ = _make_stub_editor()
        editor.model.tokenize.return_value = [1] * 1100
        corrector = DictationCorrector(Path("unused"), False)
        corrector._editor = editor
        self.assertEqual(corrector.correct("耗时十分钟"), "耗时十分钟")
        self.assertFalse(corrector.last_handled_numbers)
