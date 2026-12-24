"""智能热词的候选位置、误改保护和词库更新。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from core.hotword.hot_phoneme import PhonemeCorrector
from core.server.engines.qwen_asr_gguf.hotwords import HotwordIndex, confirmed_text


class HotwordTest(TestCase):
    def test_homophones_and_blacklist_are_scoped_to_each_occurrence(self):
        matcher = PhonemeCorrector()
        matcher.update_hotwords("Claude | cloud ~~~ weather\nClaude Code | cloud code")
        text = "cloud weather one two three four five six cloud code"
        self.assertEqual([(text[m.start:m.end], m.hotword) for m in matcher.candidates(text)],
                         [("cloud code", "Claude Code")])
        self.assertEqual(matcher.candidates("Claude Code"), [])
        self.assertEqual(matcher.correct("cloud code").text, "Claude Code")

    def test_only_confirmed_spans_change(self):
        matcher = PhonemeCorrector()
        matcher.update_hotwords("辛特拉\nScotturb")
        text = "Scoturb 403 路不去新特拉"
        hits = matcher.candidates(text)
        self.assertEqual(confirmed_text(text, "Scotturb四零三路不去新特拉", hits),
                         "Scotturb 403 路不去新特拉")
        for unrelated in ["Scotturb 403 路去辛特拉", "Scotturb 402 路不去辛特拉", "辛特拉"]:
            self.assertEqual(confirmed_text(text, unrelated, hits), text)

    def test_reload_and_clear(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "hot.txt"
            index = HotwordIndex(path)
            self.assertEqual(index.candidates("新特拉", .85), [])
            path.write_text("辛特拉", encoding="utf-8-sig")
            self.assertEqual(index.candidates("新特拉", .85)[0].hotword, "辛特拉")
            path.write_text("# 辛特拉", encoding="utf-8")
            self.assertEqual(index.candidates("新特拉", .85), [])


class ProtocolTest(TestCase):
    def test_old_packets_and_smart_round_trip(self):
        import json
        from core.protocol import AudioMessage, RecognitionMessage

        old = dict(task_id="mic", source="mic", data="", is_final=True, time_start=0)
        self.assertIsNone(AudioMessage.from_dict(old).hotword_threshold)
        audio = AudioMessage(**old, hotword_threshold=0.85)
        self.assertEqual(AudioMessage.from_dict(json.loads(audio.to_json())), audio)
        old_result = dict(task_id="mic", is_final=True, time_start=0, time_submit=1,
                          time_complete=2, duration=1, text="告别")
        self.assertFalse(RecognitionMessage.from_dict(old_result).hotwords_reviewed)
        result = RecognitionMessage(**old_result, hotwords_reviewed=True)
        self.assertEqual(RecognitionMessage.from_dict(json.loads(result.to_json())), result)
