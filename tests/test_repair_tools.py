"""Tests for the two one-off repair tools used to refill a truncated crawl.

``tools/mirrors/fill_from_deqixss.py`` and ``tools/epub/realign_translated.py``
exist because a mirror silently dropped a block of chapters: the first splits a
page that concatenates two chapters, the second keeps a translated EPUB in step
with the renumbered source. Both are load-bearing when the repair is re-run, so
pin the two decisions that make them correct.
"""

import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fill = _load("fill_from_deqixss", os.path.join("tools", "mirrors", "fill_from_deqixss.py"))
realign = _load("realign_translated", os.path.join("tools", "epub", "realign_translated.py"))


class TestSplitMergedChapterPage(unittest.TestCase):
    def test_a_page_holding_two_chapters_is_split_on_its_end_marker(self):
        paras = [
            "第346章 遥遥领先",
            "第一段。",
            "(本章完)",
            "第347章 冯楠舒的家人来兴师问罪？",
            "第347章 冯楠舒的家人来兴师问罪？",
            "第二段。",
            "(本章完)",
        ]
        chunks = fill.split_chapters(paras)
        self.assertEqual([t for t, _ in chunks], ["第346章 遥遥领先", "第347章 冯楠舒的家人来兴师问罪？"])
        self.assertEqual(chunks[0][1], ["第一段。"])
        # the doubled title line of the merged chapter must not leak into its body
        self.assertEqual(chunks[1][1], ["第二段。"])

    def test_a_single_chapter_page_keeps_every_paragraph(self):
        chunks = fill.split_chapters(["第344章 与虎谋皮", "甲。", "乙。"])
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0][1], ["甲。", "乙。"])

    def test_the_body_keeps_lines_that_only_look_like_a_title(self):
        chunks = fill.split_chapters(["第344章 与虎谋皮", "甲。", "第345章 宇宙的尽头是躺平"])
        self.assertEqual(chunks[0][1], ["甲。", "第345章 宇宙的尽头是躺平"])


class TestRealignPlan(unittest.TestCase):
    def _names(self, count):
        return [realign.chap_name(n) for n in range(1, count + 1)]

    def test_chapters_after_the_insertion_point_read_the_old_file_before_it(self):
        plan, reused, inserted, orphaned = realign.plan_entries(
            self._names(20), set(self._names(18)), insert_at=5, count=2
        )
        where = dict(plan)
        self.assertEqual(where[realign.chap_name(4)], realign.chap_name(4))
        # new chapters 5 and 6 have no translation yet -> source text
        self.assertEqual(where[realign.chap_name(5)], "source")
        self.assertEqual(where[realign.chap_name(6)], "source")
        # chapter 7 is old chapter 5
        self.assertEqual(where[realign.chap_name(7)], realign.chap_name(5))
        self.assertEqual(where[realign.chap_name(9)], realign.chap_name(7))
        # 4 chapters before the insertion point + old 5..18 shift up to new 7..20
        self.assertEqual((reused, inserted, orphaned), (18, 2, 0))

    def test_a_chapter_without_a_counterpart_falls_back_to_the_source_text(self):
        plan, reused, inserted, orphaned = realign.plan_entries(
            self._names(10), set(self._names(3)), insert_at=5, count=2
        )
        where = dict(plan)
        self.assertEqual(where[realign.chap_name(10)], "source")
        self.assertEqual((reused, inserted, orphaned), (3, 2, 5))

    def test_non_chapter_entries_are_taken_from_the_new_book(self):
        plan, _, _, _ = realign.plan_entries(
            ["mimetype", "EPUB/nav.xhtml", realign.chap_name(1)], {"EPUB/nav.xhtml"}, 5, 2
        )
        where = dict(plan)
        self.assertEqual(where["EPUB/nav.xhtml"], "source")
        self.assertEqual(where["mimetype"], "source")


if __name__ == "__main__":
    unittest.main()
