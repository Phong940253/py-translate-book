# -*- coding: utf-8 -*-
"""Unit tests for tools/strip_title_para.py (mirror repeats the heading as <p>)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tools.strip_title_para import repair, repeats_title  # noqa: E402

IDEO = "\u3000"


class TitleParagraphTests(unittest.TestCase):
    def test_the_heading_repeated_as_a_paragraph_is_detected(self):
        self.assertTrue(repeats_title(
            "都重生了谁谈恋爱啊 第1章 钱呢？我的钱呢？", "第1章钱呢？我的钱呢？"))
        self.assertTrue(repeats_title(
            "重生之邻家双子初长成 第388章 如果是对的人", "第388章如果是对的人"))

    def test_real_story_text_is_not_a_heading(self):
        self.assertFalse(repeats_title(
            "都重生了谁谈恋爱啊 第1章 钱呢？我的钱呢？", "“彩礼三十万，一分都不能少！”"))
        # Short line that happens to end the same way but is longer than the
        # prefix allows, or shorter than the 4-character floor.
        self.assertFalse(repeats_title("都重生了谁谈恋爱啊 第1章 钱呢？我的钱呢？", "钱呢？"))
        self.assertFalse(repeats_title(
            "都重生了谁谈恋爱啊 十万均，感个言", "这本书写了很久，谢谢大家，感个言"))

    def test_repair_drops_exactly_one_line_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "0001.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join([
                    "都重生了谁谈恋爱啊 第1章 钱呢？我的钱呢？",
                    IDEO + "第1章钱呢？我的钱呢？",
                    IDEO + "“彩礼三十万，一分都不能少！”",
                    IDEO + "“我不是在乎钱。”",
                ]) + "\n")
            self.assertTrue(repair(path, apply=False))
            with open(path, encoding="utf-8") as fh:
                self.assertIn("第1章钱呢", fh.read(), "dry-run must not write")
            self.assertTrue(repair(path, apply=True))
            with open(path, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            self.assertEqual(lines[1].strip(), "“彩礼三十万，一分都不能少！”")
            self.assertEqual(len(lines), 3)
            self.assertFalse(repair(path, apply=True), "second pass finds nothing")


if __name__ == "__main__":
    unittest.main()
