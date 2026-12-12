# -*- coding: utf-8 -*-
"""Chapter titles must not carry the book name (crawler.titles + repair tool).

Reported for `都重生了谁谈恋爱啊`: every one of the 756 chapter titles in the
EPUB read "都重生了谁谈恋爱啊 第1章 …", because the ixdzs chapter page's own
``<h1>`` carries the book name and the crawler used it verbatim. The table of
contents has the clean form, so the heading is reduced to it.
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from crawler.titles import clean_chapter_title, strip_book_prefix  # noqa: E402
from tools.strip_book_prefix import apply_changes, plan  # noqa: E402

BOOK = "都重生了谁谈恋爱啊"
IDEO = "\u3000"


class StripBookPrefixTest(unittest.TestCase):
    def test_the_book_name_and_its_separator_are_removed(self):
        self.assertEqual(
            strip_book_prefix("都重生了谁谈恋爱啊 第1章 钱呢？我的钱呢？", BOOK),
            "第1章 钱呢？我的钱呢？",
        )
        self.assertEqual(strip_book_prefix(f"{BOOK}第2章 重生的使命", BOOK), "第2章 重生的使命")

    def test_wrappers_and_separators_are_all_handled(self):
        for heading in (
            f"《{BOOK}》 第3章 赚钱真的不容易",
            f"【{BOOK}】第3章 赚钱真的不容易",
            f"{BOOK}：第3章 赚钱真的不容易",
            f"{BOOK}·第3章 赚钱真的不容易",
            f"{BOOK} - 第3章 赚钱真的不容易",
        ):
            self.assertEqual(strip_book_prefix(heading, BOOK), "第3章 赚钱真的不容易", heading)

    def test_a_title_that_does_not_start_with_the_book_name_is_untouched(self):
        self.assertEqual(strip_book_prefix("第9章 我不是在乎钱", BOOK), "第9章 我不是在乎钱")
        # A book name that only appears later in the title is story text.
        self.assertEqual(strip_book_prefix("第9章 都重生了谁谈恋爱啊的结局", BOOK),
                         "第9章 都重生了谁谈恋爱啊的结局")

    def test_a_heading_that_is_only_the_book_name_is_kept(self):
        # Better a wrong title than an empty one: an empty heading loses the
        # chapter's identity in the EPUB and in the reader.
        self.assertEqual(strip_book_prefix(BOOK, BOOK), BOOK)


class CleanChapterTitleTest(unittest.TestCase):
    def test_the_table_of_contents_wins_when_both_say_the_same(self):
        self.assertEqual(
            clean_chapter_title(f"{BOOK} 第1章 钱呢？我的钱呢？", BOOK, "第1章 钱呢？我的钱呢？"),
            "第1章 钱呢？我的钱呢？",
        )
        # Punctuation/space differences are not a different chapter.
        self.assertEqual(
            clean_chapter_title(f"{BOOK} 第1章 钱呢?我的钱呢?", BOOK, "第1章 钱呢？我的钱呢？"),
            "第1章 钱呢？我的钱呢？",
        )

    def test_a_page_heading_that_says_something_else_is_kept(self):
        self.assertEqual(
            clean_chapter_title(f"{BOOK} 第7章 加更说明（求月票）", BOOK, "第7章 加更说明"),
            "第7章 加更说明（求月票）",
        )

    def test_a_page_heading_that_only_dropped_the_numbering_keeps_the_toc_form(self):
        # xszj.org book 37677 (我女友是up主) puts the bare title in <title>, so
        # every chapter lost its "第N章" and the reader showed 485 unnumbered
        # headings.
        self.assertEqual(
            clean_chapter_title("“让我做你女朋友好不好？”", BOOK, "第1章 “让我做你女朋友好不好？”"),
            "第1章 “让我做你女朋友好不好？”",
        )
        self.assertEqual(
            clean_chapter_title("运气的尽头", BOOK, "第十二回 运气的尽头"),
            "第十二回 运气的尽头",
        )
        # ... but a heading that says more than the TOC still wins.
        self.assertEqual(
            clean_chapter_title("加更说明（求月票）", BOOK, "第7章 加更说明"),
            "加更说明（求月票）",
        )

    def test_a_missing_page_heading_falls_back_to_the_toc(self):
        self.assertEqual(clean_chapter_title("", BOOK, "第1章 钱呢？"), "第1章 钱呢？")
        self.assertEqual(clean_chapter_title("", "", "第1章 钱呢？"), "第1章 钱呢？")

    def test_an_empty_everything_is_empty_not_a_crash(self):
        self.assertEqual(clean_chapter_title("", "", ""), "")


class RepairToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raw = os.path.join(self.tmp.name, "raw")
        os.makedirs(self.raw)
        meta = {
            "title": BOOK,
            "chapters": [
                {"ordernum": "1", "title": "第1章 钱呢？我的钱呢？"},
                {"ordernum": "2", "title": "第2章 重生的使命是搞钱"},
            ],
        }
        with open(os.path.join(self.tmp.name, "chapters.json"), "w", encoding="utf-8") as handle:
            json.dump(meta, handle, ensure_ascii=False)
        self.write("0001.txt", [
            f"{BOOK} 第1章 钱呢？我的钱呢？",
            IDEO + "“彩礼三十万，一分都不能少！”",
        ])
        self.write("0002.txt", ["第2章 重生的使命是搞钱", IDEO + "“重生回来第一件事。”"])

    def write(self, name, lines):
        with open(os.path.join(self.raw, name), "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")

    def read(self, name):
        with open(os.path.join(self.raw, name), encoding="utf-8") as handle:
            return handle.read().splitlines()

    def test_only_the_prefixed_title_is_planned(self):
        changes = plan(self.tmp.name)
        self.assertEqual([os.path.basename(path) for path, _old, _new in changes], ["0001.txt"])
        self.assertEqual(changes[0][2], "第1章 钱呢？我的钱呢？")

    def test_apply_rewrites_line_one_and_keeps_the_body(self):
        self.assertEqual(apply_changes(plan(self.tmp.name)), 1)
        self.assertEqual(self.read("0001.txt"),
                         ["第1章 钱呢？我的钱呢？", IDEO + "“彩礼三十万，一分都不能少！”"])

    def test_running_it_twice_changes_nothing(self):
        apply_changes(plan(self.tmp.name))
        self.assertEqual(plan(self.tmp.name), [])


if __name__ == "__main__":
    unittest.main()
