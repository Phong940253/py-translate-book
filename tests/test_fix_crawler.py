"""Regression tests for the crawler bugs found by the audit (offline)."""

import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from crawler import crawl, deqixss, fanqie, ixdzs, titles, xszj  # noqa: E402
from crawler.rawfile import rebuild_rawdir, safe_filename  # noqa: E402
from crawler.to_epub import build_epub  # noqa: E402


class StoryTextIsKept(unittest.TestCase):
    def test_a_name_in_the_title_is_not_cut_from_the_first_sentence(self):
        for title, line in (("第3章 陈默", "陈默走进教室，所有人都看了过来。"),
                            ("第12章 杭州", "杭州的冬天很冷。"),
                            ("番外", "番外的故事从这里开始。"),
                            ("第3章 陈默", "陈默，你来一下。")):
            self.assertEqual(crawl.strip_glued_title(title, [line]), [line])

    def test_a_short_line_inside_a_long_opening_is_not_a_blob(self):
        head = "他站在走廊里想了很久。" * 8 + "……" + "最后他还是推开了那扇门，把话全部说了出来。" * 8
        paras = [head, "……", "她没有回答。", "风吹了过来。"]
        self.assertEqual(crawl.strip_leading_blob(paras), paras)
        ends_with_it = ["他站在走廊里想了很久。" * 20 + "……", "……", "她没有回答。", "风。"]
        self.assertEqual(crawl.strip_leading_blob(ends_with_it), ends_with_it)

    def test_a_blob_whose_chapter_starts_with_short_lines_is_still_dropped(self):
        rest = ["“早。”", "“早。”"] + [f"第{i}段的正文，写得稍微长一点，好让它像真的一样。" for i in range(9)]
        self.assertEqual(crawl.strip_leading_blob(["开头。" + " ".join(rest)] + rest), ["开头。"] + rest)

    def test_dialogue_that_says_the_title_is_kept(self):
        paras = ["“你怎么在这！”", "她愣住了。"]
        self.assertEqual(crawl.drop_heading_paragraphs("第5章 你怎么在这？", paras), paras)
        # a title that is itself a quotation is still recognised
        self.assertEqual(crawl.drop_heading_paragraphs("第1章 “你好？”", ["“你好？”", "正文。"]), ["正文。"])


class Titles(unittest.TestCase):
    def test_ordinary_words_are_not_numbering(self):
        for title in ("第3章 第二节课", "第3章 第一回合的较量", "第7章 第二章节的秘密", "第3章 第一章的结局"):
            self.assertEqual(titles.drop_duplicate_numbering(title), title)
            self.assertEqual(titles.clean_chapter_title(title, "书", title), title)
        self.assertEqual(titles.drop_duplicate_numbering("第11章 第十一章 磨剑"), "第十一章 磨剑")

    def test_a_title_starting_with_the_book_name_is_whole(self):
        self.assertEqual(titles.clean_chapter_title("重生归来", "重生", "第1章 重生归来"), "第1章 重生归来")
        self.assertEqual(titles.strip_book_prefix("重生归来", "重生"), "重生归来")

    def test_same_chapter(self):
        self.assertEqual(titles.chapter_number("第一百零三章 x"), 103)
        self.assertEqual(titles.chapter_number("第十二章"), 12)
        self.assertTrue(titles.same_chapter("第3章 丙", "第三章 丙丁"))
        self.assertTrue(titles.same_chapter("番外 林清薇", "第1400章 番外 林清薇"))
        self.assertFalse(titles.same_chapter("第2章 乙", "第3章 丙"))
        self.assertFalse(titles.same_chapter("第2章", "第3章"))

    def test_xszj_title_with_dashes_and_entities(self):
        page = "<title>第5章 A-B计划&amp;&quot;序&quot;-书名第5章(1/1)-小说之家</title>"
        self.assertEqual(xszj.chapter_title_from_html(page), '第5章 A-B计划&"序"')

    def test_real_zhu_words_survive(self):
        for word in ("原著", "巨著", "土著", "专著", "译著", "名著", "编著者"):
            self.assertEqual(deqixss.normalize_text(word), word)
        self.assertEqual(deqixss.normalize_text("他看著她"), "他看着她")


class FanqieArchive(unittest.TestCase):
    TOC = ["第1章 开始", "请假条", "第2章 继续", "请假条", "第3章 原名", "第4章 末"]
    DUMP = ("第1章 开始\n甲一\n请假条\n第一次\n第2章 继续\n乙一\n请假条\n第二次\n"
            "第3章 改名后\n丙一\n第4章 末\n丁一")

    def test_repeated_and_renamed_titles_keep_their_own_text(self):
        self.assertEqual(fanqie.split_archive_sections(self.DUMP, self.TOC),
                         [["甲一"], ["第一次"], ["乙一"], ["第二次"], ["丙一"], ["丁一"]])

    def test_an_ambiguous_title_is_left_to_the_reader_page(self):
        got = fanqie.split_archive_sections("请假条\n只有一次", ["请假条", "请假条"])
        self.assertEqual(got, [None, None])

    def test_an_index_in_front_of_the_text_is_ignored(self):
        got = fanqie.split_archive_sections("第1章 a\n第2章 b\n第1章 a\n甲\n第2章 b\n乙", ["第1章 a", "第2章 b"])
        self.assertEqual(got, [["甲"], ["乙"]])


class BuildEpub(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = os.path.join(tmp.name, "b.epub")

    def test_control_characters_do_not_break_the_book(self):
        build_epub("书", "a\x08", [{"title": "第1章 \x08坏", "paragraphs": ["好\x0b"]}], self.out)
        with zipfile.ZipFile(self.out) as zf:
            self.assertIn("第1章 坏", zf.read("EPUB/chap_0001.xhtml").decode("utf-8"))

    def test_a_failed_write_leaves_the_old_book(self):
        chapters = [{"title": "第1章", "paragraphs": ["好"]}]
        build_epub("书", "a", chapters, self.out)
        with open(self.out, "rb") as handle:
            before = handle.read()
        with mock.patch("ebooklib.epub.EpubWriter._write_items", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                build_epub("书", "a", chapters, self.out)
        with open(self.out, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_titles_windows_refuses_become_legal_names(self):
        self.assertEqual(safe_filename("Re:从零?"), "Re：从零？")
        self.assertEqual(safe_filename("???"), "？？？")
        self.assertEqual(safe_filename(""), "book")


class RebuildRawdir(unittest.TestCase):
    def test_a_failure_puts_the_old_folder_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = os.path.join(tmp, "raw")
            os.makedirs(raw)
            with open(os.path.join(raw, "0001.txt"), "w", encoding="utf-8") as handle:
                handle.write("old")

            def fail():
                raise OSError("no space")

            with self.assertRaises(OSError):
                rebuild_rawdir(raw, {"0002.txt": "0001.txt"}, {"0001.txt": "new"}, fail)
            self.assertEqual(os.listdir(raw), ["0001.txt"])


class CrawlRuns(unittest.TestCase):
    """The command itself, against a fake ixdzs."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        os.makedirs(os.path.join(self.dir, "raw"))
        self.fetched = []
        self.bodies = {}

    def local(self, names):
        """A finished crawl holding ``names``."""
        toc = [self.entry(i, t) for i, t in enumerate(names, 1)]
        self.save("chapters.json", {"title": "书", "author": "a", "chapters": toc})
        self.save("progress.json", [c["ordernum"] for c in toc])
        for i, title in enumerate(names, 1):
            with open(os.path.join(self.dir, "raw", f"{i:04d}.txt"), "w", encoding="utf-8") as handle:
                handle.write(f"{title}\n　　OLD {title}\n")

    @staticmethod
    def entry(i, title):
        return {"ordernum": str(i), "title": title, "url": f"https://x/read/1/p{i}.html"}

    def save(self, name, obj):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as handle:
            json.dump(obj, handle, ensure_ascii=False)

    def load(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as handle:
            return json.load(handle)

    def raw(self, n):
        with open(os.path.join(self.dir, "raw", f"{n:04d}.txt"), encoding="utf-8") as handle:
            return handle.read()

    def run_crawl(self, site, *args):
        toc = [self.entry(i, t) for i, t in enumerate(site, 1)]

        def chapter(_session, url):
            self.fetched.append(url)
            title = toc[int(url.rsplit("/p", 1)[1][:-5]) - 1]["title"]
            return title, self.bodies.get(title, [f"NEW {title}", "二", "三"])

        argv = ["crawl", "--workdir", self.dir, "--bid", "1", "--delay", "0", *args]
        with mock.patch.object(ixdzs, "new_session", return_value=mock.Mock()), \
                mock.patch.object(ixdzs, "fetch_toc", return_value=("书", "a", toc)), \
                mock.patch.object(ixdzs, "fetch_chapter", side_effect=chapter), \
                mock.patch.object(sys, "argv", argv):
            crawl.main()

    def test_new_chapters_arrive_after_a_local_insertion(self):
        self.local(["第1章 a", "第2章 插入", "第3章 b", "第4章 c"])
        self.run_crawl(["第1章 a", "第3章 b", "第4章 c", "第5章 新"])
        self.assertEqual([c["title"] for c in self.load("chapters.json")["chapters"]],
                         ["第1章 a", "第2章 插入", "第3章 b", "第4章 c", "第5章 新"])
        self.assertIn("NEW 第5章 新", self.raw(5))
        self.assertIn("OLD 第2章 插入", self.raw(2))
        self.assertEqual(len(self.fetched), 1)

    def test_a_chapter_inserted_by_the_site_stops_the_run_untouched(self):
        self.local(["第1章 a", "第3章 b"])
        before = self.load("chapters.json")
        with self.assertRaises(SystemExit):
            self.run_crawl(["第1章 a", "第2章 补", "第3章 b"])
        self.assertEqual(self.load("chapters.json"), before)
        self.assertEqual(self.fetched, [])

    def test_a_retitled_chapter_is_not_a_shift(self):
        self.local(["第1章 a", "第2章 旧名"])
        self.run_crawl(["第1章 a", "第2章 新名", "第3章 c"])
        self.assertEqual(self.load("chapters.json")["chapters"][1]["title"], "第2章 新名")
        self.assertIn("NEW 第3章 c", self.raw(3))

    def test_resetting_one_chapter_keeps_the_other_progress(self):
        names = [f"第{i}章 x" for i in range(1, 6)]
        self.local(names)
        self.run_crawl(names, "--reset", "--from", "5", "--to", "5")
        self.assertEqual(self.load("progress.json"), ["1", "2", "3", "4", "5"])
        self.assertEqual(len(self.fetched), 1)
        self.assertIn("OLD", self.raw(4))
        self.assertIn("NEW", self.raw(5))

    def test_a_page_with_only_the_heading_stays_open(self):
        self.bodies["第2章 b"] = ["第2章 b"]
        names = ["第1章 a", "第2章 b", "第3章 c"]
        self.run_crawl(names)
        self.assertEqual(self.load("progress.json"), ["1", "3"])
        self.assertTrue(self.raw(2).startswith("第2章 b\n"))  # its place is kept
        self.bodies.clear()
        self.run_crawl(names)
        self.assertIn("NEW 第2章 b", self.raw(2))


if __name__ == "__main__":
    unittest.main()
