# -*- coding: utf-8 -*-
"""Unit tests for tools/epub/split_br_paragraphs.py (long <p> → paragraphs).

Covers:
  SB-1 : only blocks whose flattened text exceeds the cap are split, at every
         <br/>; empty segments (blank lines) are dropped, attributes kept.
  SB-2 : short blocks keep their <br/> line breaks untouched.
  SB-3 : the zip rewrite touches content documents only, backs up the EPUB,
         preserves other entries and is idempotent.
  SB-4 : --chapters limits the rewrite to the selected chapter numbers.
"""
import importlib.util
import os
import shutil
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "epub", "split_br_paragraphs.py")

_spec = importlib.util.spec_from_file_location("split_br_tool", TOOL)
split_br = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(split_br)

LONG = ('<p class="scene">Một hai ba bốn năm sáu<br/>Bảy tám chín mười<br/>'
        '<br/>&nbsp;<br/>Mười một mười hai</p>')
EXPECTED = ('<p class="scene">Một hai ba bốn năm sáu</p>'
            '<p class="scene">Bảy tám chín mười</p>'
            '<p class="scene">Mười một mười hai</p>')


def make_epub(path, docs):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", "<container/>")
        zf.writestr("EPUB/style.css", "p { color: red }")
        for name, text in docs.items():
            zf.writestr(name, text)


class SplitBrParagraphsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="split-br-")
        self.epub = os.path.join(self.tmp, "book.epub")
        make_epub(self.epub, {
            "EPUB/chap_0001.xhtml":
                '<h2>Chương 1</h2>' + LONG + "<p>Ngắn<br/>một dòng.</p>",
            "EPUB/chap_0002.xhtml":
                "<p>Đoạn dài thứ hai nhiều chữ<br/>và một đoạn nữa.</p>",
            "EPUB/nav.xhtml": "<a>Chương 1</a>",
        })

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read(self, name):
        with zipfile.ZipFile(self.epub) as zf:
            return zf.read(name).decode("utf-8")

    def test_splits_long_block_drops_empty_parts_and_keeps_attrs(self):
        new, blocks, paragraphs, details = split_br.split_paragraphs(
            "<h2>T</h2>" + LONG, min_chars=20)
        self.assertEqual(blocks, 1)
        self.assertEqual(paragraphs, 3)
        self.assertEqual(details, [(len("Một hai ba bốn năm sáu Bảy tám chín "
                                        "mười Mười một mười hai"), 3)])
        self.assertEqual(new, "<h2>T</h2>" + EXPECTED)

    def test_short_block_keeps_br(self):
        raw = '<p>Ngắn<br/>một dòng.</p>'
        new, blocks, paragraphs, details = split_br.split_paragraphs(
            raw, min_chars=6000)
        self.assertEqual((new, blocks, paragraphs, details), (raw, 0, 0, []))
        # below the cap but over a custom cap: still split
        _, blocks, _, _ = split_br.split_paragraphs(raw, min_chars=5)
        self.assertEqual(blocks, 1)

    def test_apply_rewrites_content_and_is_idempotent(self):
        blocks, paragraphs, backup = split_br.apply_to_zip(
            self.epub, min_chars=20)
        self.assertEqual((blocks, paragraphs), (2, 5))
        self.assertTrue(os.path.isfile(backup))

        with zipfile.ZipFile(backup) as zf:
            self.assertIn(LONG, zf.read("EPUB/chap_0001.xhtml").decode("utf-8"))

        self.assertEqual(self.read("EPUB/chap_0001.xhtml"),
                         '<h2>Chương 1</h2>' + EXPECTED
                         + "<p>Ngắn<br/>một dòng.</p>")
        self.assertEqual(self.read("EPUB/chap_0002.xhtml"),
                         "<p>Đoạn dài thứ hai nhiều chữ</p>"
                         "<p>và một đoạn nữa.</p>")
        self.assertEqual(self.read("EPUB/nav.xhtml"), "<a>Chương 1</a>")
        self.assertEqual(self.read("EPUB/style.css"), "p { color: red }")
        with zipfile.ZipFile(self.epub) as zf:
            self.assertIsNone(zf.testzip())

        self.assertEqual(split_br.plan(self.epub, min_chars=20), [])
        again, _, _ = split_br.apply_to_zip(self.epub, min_chars=20)
        self.assertEqual(again, 0)
        self.assertEqual(self.read("EPUB/chap_0001.xhtml"),
                         '<h2>Chương 1</h2>' + EXPECTED
                         + "<p>Ngắn<br/>một dòng.</p>")

    def test_chapter_filter(self):
        blocks, _, _ = split_br.apply_to_zip(
            self.epub, min_chars=20, chapters={2})
        self.assertEqual(blocks, 1)
        self.assertIn(LONG, self.read("EPUB/chap_0001.xhtml"))
        self.assertEqual(self.read("EPUB/chap_0002.xhtml"),
                         "<p>Đoạn dài thứ hai nhiều chữ</p>"
                         "<p>và một đoạn nữa.</p>")


if __name__ == "__main__":
    unittest.main()
