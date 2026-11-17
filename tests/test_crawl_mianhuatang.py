# -*- coding: utf-8 -*-
"""Offline tests for tools/mirrors/crawl_mianhuatang.py and apply_official_meta.py.

Covers:
  MH-1 : title cleanup removes 第一卷 and the mirror's (第n/m页) marker.
  MH-2 : extract_page finds the partial text, payload, and page marker;
         #morecontent trailer is removed.
  MH-3 : next_page_url follows only `_N.html` page links, not the next chapter.
  MH-4 : ad lines and consecutive duplicates are removed.
  MH-5 : trim_overlap removes a repeated boundary block.
  MH-6 : flatten_official flattens all volumes from the Zongheng JSON.
"""
import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIRRORS = os.path.join(ROOT, "tools", "mirrors")


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(MIRRORS, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mht = load("crawl_mht_test", "crawl_mianhuatang.py")
meta_tool = load("apply_meta_test", "apply_official_meta.py")


class CrawlMianhuatangTest(unittest.TestCase):
    def test_clean_title_removes_volume_and_page_marker(self):
        self.assertEqual(
            mht.clean_title("第一卷 第23章 逛超市(第1/2页)"),
            "第23章 逛超市",
        )
        self.assertEqual(mht.clean_title("第1章 落水少女"), "第1章 落水少女")

    def test_extract_page_partial_payload_and_trailer(self):
        html = (
            '<html><body><h1>第一卷 第23章 逛超市(第1/2页)</h1>'
            '<div id="chaptercontent"><p>第一段</p>'
            '<p>http://mianhuatang123.com 广告</p>'
            '<div id="morecontent"><p>更多内容加载中...请稍候...</p></div></div>'
            '<script>var c="YWJj";</script></body></html>'
        )
        page = mht.extract_page(html, "fallback", "https://x/book/6vk4/5ah3.html")
        self.assertEqual(page["title"], "第23章 逛超市")
        self.assertEqual((page["page"], page["total"]), (1, 2))
        self.assertEqual(page["c"], "YWJj")
        self.assertIn("第一段", page["partial"])
        self.assertIn("广告", page["partial"])  # ad filtering happens later
        self.assertNotIn("更多内容加载中", page["partial"])

    def test_next_page_url_only_accepts_page_suffix(self):
        base = "https://www.mianhuatang123.com"
        page_html = '<script>const next_page = "/book/6vk4/5ah3_2.html";</script>'
        self.assertEqual(
            mht.next_page_url(page_html, base, 1),
            base + "/book/6vk4/5ah3_2.html",
        )
        chapter_html = '<script>const next_page = "/book/6vk4/6ah3.html";</script>'
        self.assertIsNone(mht.next_page_url(chapter_html, base, 1))

    def test_clean_lines_filters_ads_and_duplicates(self):
        lines = [
            "第一段",
            "第一段",
            "孤独的蜡烛提示您：看后求收藏（新棉花糖小说网mianhuatang123.com）",
            "第二段",
            "https://example.com",
            "第三段",
        ]
        self.assertEqual(mht.clean_lines(lines), ["第一段", "第二段", "第三段"])

    def test_trim_overlap(self):
        prefix = ["a", "b", "c"]
        suffix = ["b", "c", "d"]
        self.assertEqual(mht.trim_overlap(prefix, suffix), ["d"])
        self.assertEqual(mht.trim_overlap(["a"], ["b"]), ["b"])

    def test_flatten_official(self):
        data = {
            "result": {
                "chapterList": [
                    {"chapterViewList": [{"chapterName": "第1章"}]},
                    {"chapterViewList": [{"chapterName": "第2章"}, {"chapterName": "第3章"}]},
                ]
            }
        }
        self.assertEqual(
            [c["chapterName"] for c in meta_tool.flatten_official(data)],
            ["第1章", "第2章", "第3章"],
        )


if __name__ == "__main__":
    unittest.main()
