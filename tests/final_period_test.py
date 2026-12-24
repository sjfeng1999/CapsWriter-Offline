"""麦克风听写的句末处理，无需桌面或模型。"""
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from config_client import ClientConfig
from core.protocol import RecognitionMessage

with patch.dict(sys.modules, {name: MagicMock() for name in (
    "keyboard", "pyclip", "pynput", "core.client.app",
    "core.client.audio.file_manager", "core.client.llm.llm_write_md",
)}):
    from core.client.output import result_processor, text_output
    from core.client.state import ClientState


class FinalPeriodTest(unittest.TestCase):
    def test_default(self):
        self.assertIs(ClientConfig.add_final_period, True)
        for source, expected in [
            ("好", "好。"), ("检查一下 LLVM，", "检查一下 LLVM。"),
            ("Looks good", "Looks good."), ("已经好了。", "已经好了。"),
            ("他说“可以吗？”", "他说“可以吗？”"), ("好！", "好！"),
            ("等一下……", "等一下……"), ("", ""), ("  ", "  "), ("下一行\n", "下一行\n"),
        ]:
            with self.subTest(source=source):
                self.assertEqual(result_processor._format_dictation(source), expected)

    def test_spoken_commands_take_precedence(self):
        commands = {"先这样逗号": "先这样，", "结束回车": "结束\n"}
        for source, expected in commands.items():
            self.assertEqual(result_processor._format_dictation(source + "。", commands.get), expected)

    def test_disabled_restores_short_sentence_and_app_rules(self):
        long_text = "这是一句超过八个字的长句。"
        with patch.object(ClientConfig, "add_final_period", False), \
                patch.object(text_output, "get_active_window_info", return_value={}) as window:
            self.assertEqual(result_processor._format_dictation("你好。"), "你好")
            self.assertEqual(result_processor._format_dictation("你好"), "你好")
            self.assertEqual(result_processor._format_dictation(long_text), long_text)
            window.return_value = {"process_name": "WeiXin.exe"}
            self.assertEqual(result_processor._format_dictation(long_text), long_text[:-1])


class DictationOutputTest(unittest.IsolatedAsyncioTestCase):
    async def test_final_result_shared_by_output_state_and_udp(self):
        app = SimpleNamespace(state=ClientState(), output=AsyncMock())
        processor = result_processor.ResultProcessor(app)
        message = RecognitionMessage("test", False, 1, 0, 0, 1, "合入 PR", hotwords_reviewed=True)
        with patch.object(result_processor, "console"), \
                patch.object(result_processor, "broadcast_output_udp") as broadcast, \
                patch.object(result_processor, "get_active_window_info", return_value={"process_name": "WeiXin.exe"}):
            await processor._handle_message(message)
            app.output.output.assert_not_awaited()
            message.is_final = True
            await processor._handle_message(message)
            app.output.output.assert_awaited_once_with("合入 PR。", paste=True)
            self.assertEqual(app.state.last_output_text, "合入 PR。")
            broadcast.assert_called_once_with("合入 PR。")
