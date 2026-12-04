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
shu_into = _load("crawl_shu69_into", os.path.join("tools", "mirrors", "crawl_shu69_into.py"))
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


class TestMatchShu69ByChapterNumber(unittest.TestCase):
    """69shuba adds entries that are not chapters, so positions drift.

    Book 511279 on 69shuba (49986) carries five of them ("填坑节番外预告",
    "完本感言", …) in the middle of the catalogue: mapping by list position would
    hand chapter 393 the text of an announcement and shift every chapter after
    it by one.
    """

    LOCAL = [{"title": "第1章 开始"}, {"title": "第2章 中间"}, {"title": "第3章 结尾"}]
    REMOTE = [
        {"title": "第1章 开始", "url": "u1"},
        {"title": "填坑节番外预告", "url": "u-extra"},
        {"title": "第2章 中", "url": "u2"},      # 69shuba truncates titles
        {"title": "完本感言", "url": "u-end"},
        {"title": "第3章 结尾", "url": "u3"},
    ]

    def test_an_extra_entry_does_not_shift_the_pairs(self):
        pairs = shu_into.map_by_number(self.LOCAL, self.REMOTE)
        self.assertEqual([partner["url"] for _, partner in pairs], ["u1", "u2", "u3"])

    def test_a_chapter_with_no_partner_is_reported_not_guessed(self):
        # One orphan in a large catalogue: warn and leave that chapter alone
        # rather than pairing it with whatever sits next.
        local = [{"title": f"第{n}章 x"} for n in range(1, 40)]
        local[1] = {"title": "第99章 只有本地有"}   # 69shuba has no 第99章
        remote = [{"title": f"第{n}章 x", "url": f"u{n}"} for n in range(1, 40)]
        pairs = shu_into.map_by_number(local, remote)
        self.assertEqual(len(pairs), 38)
        self.assertNotIn("第99章 只有本地有", [a["title"] for a, _ in pairs])

    def test_a_catalogue_that_mostly_fails_to_match_stops_the_run(self):
        local = [{"title": f"第{n}章 x"} for n in range(1, 40)]
        with self.assertRaises(SystemExit):
            shu_into.map_by_number(local, self.REMOTE)


fill_xszj = _load("fill_from_xszj", os.path.join("tools", "mirrors", "fill_from_xszj.py"))
renumber = _load("renumber_cache", os.path.join("tools", "tts", "renumber_cache.py"))


class TestInsertionAnchors(unittest.TestCase):
    """The three tools must agree on where a chapter sits after an insertion.

    ``fill_from_xszj`` renumbers raw files by position, ``realign_translated``
    moves translated bodies by ``insert positions - i``, and the TTS cache has
    to invert that shift. If they disagree by one, chapter N plays chapter N-1's
    audio — silent, and only audible on a phone.
    """

    inserts = [167, 170, 176, 259]

    def test_anchor_is_the_new_position_minus_the_inserts_before_it(self):
        self.assertEqual(renumber.anchors_of(self.inserts), [166, 168, 173, 255])

    def test_old_chapter_before_an_insert_keeps_its_slot(self):
        anchors = renumber.anchors_of(self.inserts)
        self.assertEqual(renumber.new_number(166, anchors), 166)
        self.assertEqual(renumber.new_number(167, anchors), 168)
        self.assertEqual(renumber.new_number(168, anchors), 169)

    def test_old_chapter_after_an_insert_is_pushed_by_the_inserts_before_it(self):
        anchors = renumber.anchors_of(self.inserts)
        self.assertEqual(renumber.new_number(169, anchors), 171)
        self.assertEqual(renumber.new_number(488, anchors), 492)


class TestPlanInsertions(unittest.TestCase):
    def _plan(self, title, after):
        return {"after": after, "title": title, "url": "u", "paragraphs": ["p"]}

    def test_the_new_chapter_lands_right_after_its_anchor(self):
        entries = [{"ordernum": "1", "title": "第1章 a", "url": "x"},
                   {"ordernum": "2", "title": "第2章 b", "url": "y"}]
        out = fill_xszj.inserted_titles(entries, [self._plan("第2章 c", 1)])
        self.assertEqual([c["title"] for c in out], ["第1章 a", "第2章 c", "第2章 b"])
        self.assertEqual(out[1]["_body"], ["p"])

    def test_an_unknown_anchor_fails_loudly(self):
        entries = [{"ordernum": "1", "title": "第1章 a", "url": "x"}]
        with self.assertRaises(SystemExit):
            fill_xszj.inserted_titles(entries, [self._plan("第9章 z", 42)])


class TestMergeNav(unittest.TestCase):
    def test_translated_titles_win_and_inserted_chapters_keep_the_source_one(self):
        source = ('<ol><li><a href="chap_0001.xhtml">第1章 a</a></li>'
                  '<li><a href="chap_0002.xhtml">第2章 b</a></li>'
                  '<li><a href="chap_0003.xhtml">第3章 c</a></li></ol>')
        old = ('<ol><li><a href="chap_0001.xhtml">Chương 1: a</a></li>'
               '<li><a href="chap_0002.xhtml">Chương 2: b</a></li></ol>')
        merged = realign.merge_nav(source, old, [2])
        self.assertIn("Chương 1: a", merged)
        self.assertIn("第2章 b", merged)          # inserted: no translation yet
        self.assertIn("Chương 2: b", merged)      # old chapter 2 moved to slot 3
        self.assertNotIn("第3章 c", merged)

    def test_a_missing_old_nav_leaves_the_source_alone(self):
        source = '<a href="chap_0001.xhtml">第1章 a</a>'
        self.assertEqual(realign.merge_nav(source, "", [1]), source)
