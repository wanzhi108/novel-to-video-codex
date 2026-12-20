"""不启动 GPU，只在本地编剧边界替换推理。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from story import plan_story


def card(summary="客人递来铜牌", seconds=3):
    return dict(title="雨夜", summary=summary, testimony="掌柜自称师父", hook="是谁？",
                shots=[dict(actor="灰袖客人", action="递牌", prompt="近景，客人伸手递牌。",
                            dialogue="", seconds=seconds, prop="来牌", before="客人手中", after="柜右")])


class StoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def plan(self, text, n=2):
        return plan_story(self.folder, text, n, progress=lambda _: None)

    def test_chapters_preserve_prologue_short_text_and_report_all_gaps(self):
        text = "序言。\n第一章 雨夜\n递牌。\n第三章 内门\n伸出青绳。\n第五章 铜管\n发现暗道。"
        prompts = []

        def local(_, user):
            prompts.append(user)
            return card(seconds=8 if len(prompts) == 1 else 0.5)

        with patch("story.ask", local):
            result = self.plan(text)
        self.assertIn("第2章", str(result["warnings"]))
        self.assertIn("第4章", str(result["warnings"]))
        first, second = result["episodes"]
        self.assertIn("第一章 雨夜", first["source"])
        self.assertIn("第三章 内门", first["source"])
        self.assertIn("第6", second["source"])
        self.assertIn("序言", prompts[0])
        self.assertIn("伸出青绳", "".join(prompts))
        self.assertNotIn("暗道", prompts[0])
        self.assertIn("客人递来铜牌", prompts[-1])
        self.assertIn("柜右", prompts[-1])
        self.assertIn("待证实", prompts[-1])
        self.assertIn("掌柜自称师父", prompts[-1])
        self.assertNotIn("是谁？", prompts[-1])
        self.assertIn("待证实", first["summary"])
        self.assertEqual(first["shots"][0]["seconds"], 4.4)
        self.assertEqual(second["shots"][0]["seconds"], 1)
        self.assertEqual(second["shots"][0]["id"], "E002-S001")

    def test_long_single_line_not_truncated_with_or_without_heading(self):
        for heading in ("", "第一章 雨夜\n"):
            text = heading + "雨" * 8300 + "。揭晓身份。"
            inputs = []

            def local(_, user):
                inputs.append(user)
                return card("客人抵达")

            with patch("story.ask", local):
                result = self.plan(text, 1)
            episodes = result["episodes"]
            self.assertGreater(len(inputs), 2)
            self.assertEqual(sum(s.count("雨") for s in inputs), text.count("雨"))
            self.assertIn("揭晓身份", inputs[-1])
            self.assertEqual(len(episodes), 1 if heading else len(inputs))
            ids = [s["id"] for e in episodes for s in e["shots"]]
            self.assertEqual(len(set(ids)), len(inputs))

    def test_short_outline_cannot_promote_a_claim_to_fact(self):
        text = "第一章 雨夜\n客人递牌。叶玄机说母亲已去世三年。\n第二章 来客\n有人敲门。"
        inputs = []

        def local(_, user):
            inputs.append(user)
            return dict(card("叶玄机确认母亲已故。"), testimony="")

        with patch("story.ask", local):
            first, _ = self.plan(text, 1)["episodes"]
        self.assertIn("客人递牌", first["summary"])
        self.assertIn("【待证实】叶玄机说母亲已去世三年", first["summary"])
        self.assertNotIn("确认母亲已故", inputs[-1])
        self.assertIn("【待证实】叶玄机说母亲已去世三年", inputs[-1])

    def test_directory_cannot_leak_later_titles_or_erase_a_short_volume(self):
        directory = "序幕的铃声\n目录\n第一章 雨夜\n第二章 来客\n第三章 密门\n"
        volume = "第一章 雨夜\n递药。\n第二章 来客\n来人。\n第三章 密门\n敲门。"
        inputs = []

        def local(_, user):
            inputs.append(user)
            return card()

        with patch("story.ask", local):
            episodes = self.plan(directory + volume, 1)["episodes"]
            self.assertEqual(len(episodes), 3)
            self.assertIn("序幕的铃声", inputs[0])
            self.assertIn("递药", inputs[0])
            self.assertNotIn("密门", inputs[0])
            self.assertIn("第8", episodes[1]["source"])
            both = self.plan(volume + "\n" + volume, 1)["episodes"]
            self.assertEqual(len(both), 6)

    def test_prior_dialogue_repetition_is_flagged_with_both_shot_ids(self):
        reply = card()
        reply["shots"][0]["dialogue"] = "指印也能造假。"
        with patch("story.ask", return_value=reply):
            result = self.plan("第一章 雨夜\n掌柜说指印也能造假。\n第二章 内门\n青绳从门下伸出。", 1)
        self.assertTrue(any("E001-S001" in s and "E002-S001" in s for s in result["warnings"]))

    def test_resume_only_reuses_finished_unchanged_work(self):
        text = "第一章 雨夜\n送药。\n第二章 账簿\n开柜。"
        with patch("story.ask", side_effect=[card("已完成"), RuntimeError("中断")]):
            with self.assertRaises(RuntimeError):
                self.plan(text, 1)
        with patch("story.ask", return_value=card("恢复")):
            first, second = self.plan(text, 1)["episodes"]
        self.assertIn("已完成", first["summary"])
        self.assertIn("恢复", second["summary"])
        with patch("story.ask", return_value=card("新版")):
            updated = self.plan(text.replace("送药", "送信"), 1)
        self.assertIn("新版", updated["episodes"][0]["summary"])
        self.assertIn("新版", updated["episodes"][1]["summary"])

    def test_reject_invalid_story_and_bad_model_output(self):
        with self.assertRaises(ValueError):
            self.plan(" ")
        with self.assertRaises(ValueError):
            self.plan("剧情", 0)
        with patch("story.ask", return_value={"shots": []}):
            with self.assertRaises(ValueError):
                self.plan("无章节剧情")
        with patch("story.ask", return_value=card()):
            episode, = self.plan("无章节剧情")["episodes"]
        self.assertEqual(episode["shots"][0]["actor"], "灰袖客人")
        json.dumps(episode, allow_nan=False)

    def test_bad_duration_retries_and_damaged_checkpoint_rebuilds_only_its_block(self):
        text = "第一章 雨夜\n送药。\n第二章 账簿\n开柜。"
        with patch("story.ask", side_effect=[card(seconds=float("nan")), card("甲"), card("乙")]):
            self.plan(text)
        checkpoint, = (self.folder / "plan").glob("*P002-*.json")
        checkpoint.write_text("{", encoding="utf8")
        with patch("story.ask", return_value=card("修复")):
            episode, = self.plan(text)["episodes"]
        self.assertIn("甲", episode["summary"])
        self.assertIn("修复", episode["summary"])
        self.assertEqual([s["id"] for s in episode["shots"]], ["E001-S001", "E001-S002"])
