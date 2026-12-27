"""Regression tests for the tools/ bugs found by the audit (offline)."""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src")]

from crawler import ixdzs, xszj  # noqa: E402
from crawler.to_epub import build_epub  # noqa: E402
from pytb.tts import cache as tts_cache  # noqa: E402


def load(rel):
    """Import a tool by its path under tools/."""
    name = "fix_" + os.path.basename(rel)[:-3]
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", rel))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def dump(path, obj):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False)


class ToolCase(unittest.TestCase):
    """A temporary crawl workdir and a quiet way to run a tool's main()."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.raw = os.path.join(self.dir, "raw")

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def book(self, names, orders=None):
        orders = list(orders or range(1, len(names) + 1))
        os.makedirs(self.raw, exist_ok=True)
        dump(self.path("chapters.json"), {"title": "书", "author": "a", "chapters": [
            {"ordernum": str(o), "title": t, "url": f"u{o}"} for o, t in zip(orders, names)]})
        dump(self.path("progress.json"), [str(o) for o in orders])
        for order, title in zip(orders, names):
            self.write_raw(order, f"{title}\n　　BODY {title}\n　　二\n　　三\n")

    def write_raw(self, n, text):
        with open(self.path("raw", f"{n:04d}.txt"), "w", encoding="utf-8") as handle:
            handle.write(text)

    def raws(self):
        return {fn: read(self.path("raw", fn)) for fn in sorted(os.listdir(self.raw))}

    def titles(self):
        return [c["title"] for c in json.loads(read(self.path("chapters.json")))["chapters"]]

    def run_main(self, module, *argv, takes_argv=False):
        self.out = io.StringIO()
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out), \
                mock.patch.object(sys, "argv", ["tool", *argv]), mock.patch("time.sleep"):
            return module.main(list(argv)) if takes_argv else module.main()


class RawRepairTools(ToolCase):
    def test_a_failed_refetch_keeps_the_chapter(self):
        tool = load("refetch_chapters.py")
        self.book(["第1章 a", "第2章 b", "第3章 c"])
        before = self.raws()
        with mock.patch.object(xszj, "new_session", return_value=mock.Mock()), \
                mock.patch.object(xszj, "fetch_chapter", side_effect=RuntimeError("HTTP 503")):
            self.assertEqual(self.run_main(tool, "--workdir", self.dir, "--orders", "2", "--apply"), 1)
        self.assertEqual(self.raws(), before)
        self.assertIn("2", json.loads(read(self.path("progress.json"))))

    def test_only_the_heading_paragraph_is_stripped(self):
        tool = load("strip_title_para.py")
        self.book(["x"])
        self.write_raw(1, "第5章 你怎么在这里\n　　你怎么在这里\n　　她愣住了。\n　　你怎么在这里\n")
        self.assertTrue(tool.repair(self.path("raw", "0001.txt"), True))
        self.assertEqual(self.raws()["0001.txt"], "第5章 你怎么在这里\n　　她愣住了。\n　　你怎么在这里\n")
        self.write_raw(1, "第6章 你到底是谁？\n　　“你到底是谁？”\n　　她愣住了。\n")
        self.assertFalse(tool.repair(self.path("raw", "0001.txt"), True))

    def test_purge_decoy_only_forgets_what_it_removes(self):
        tool = load("purge_decoy.py")
        self.book(["a", "b"], [25, 33])
        self.write_raw(33, "b\n　　我是一个失败者，几乎不怎么注意阳光灿烂\n")
        self.run_main(tool, "--workdir", self.dir)
        self.assertEqual(len(self.raws()), 2)
        self.run_main(tool, "--workdir", self.dir, "--apply")
        self.assertEqual(list(self.raws()), ["0025.txt"])
        self.assertEqual(json.loads(read(self.path("progress.json"))), ["25"])


class FillTools(ToolCase):
    def test_xszj_insert_survives_gaps_in_the_numbering(self):
        tool = load("mirrors/fill_from_xszj.py")
        self.book(["A1", "A2", "A5", "A6", "A7", "A8"], [1, 2, 5, 6, 7, 8])
        dump(self.path("xszj_9_toc.json"), {"chapters": [{"title": "NEW", "url": "n"}]})
        dump(self.path("plan.json"), [{"after": 1, "title": "NEW"}])
        with mock.patch.object(xszj, "new_session", return_value=mock.Mock()), \
                mock.patch.object(xszj, "fetch_chapter", return_value=("NEW", ["新的正文"])):
            self.run_main(tool, "--workdir", self.dir, "--xszj-bid", "9", "--plan", self.path("plan.json"))
        heads = [text.split("\n")[0] for text in self.raws().values()]
        self.assertEqual(heads, ["A1", "NEW", "A2", "A5", "A6", "A7", "A8"])
        self.assertEqual(heads, self.titles())
        self.assertEqual(json.loads(read(self.path("progress.json"))), [str(i) for i in range(1, 8)])

    def test_ixdzs_does_not_write_another_chapter(self):
        tool = load("mirrors/fill_from_ixdzs.py")
        self.book(["第1章 甲", "第2章 乙"])
        os.remove(self.path("raw", "0002.txt"))
        toc = [{"ordernum": str(i), "title": "", "url": str(i)} for i in (1, 2)]
        body = ["这是正文" * 60] * 3
        with mock.patch.object(ixdzs, "new_session", return_value=mock.Mock()), \
                mock.patch.object(ixdzs, "fetch_toc", return_value=("t", "a", toc)), \
                mock.patch.object(ixdzs, "fetch_chapter", return_value=("第3章 丙", body)) as fetch:
            args = ("--workdir", self.dir, "--bid", "1")
            self.assertEqual(self.run_main(tool, *args), 1)
            self.assertNotIn("0002.txt", self.raws())
            fetch.return_value = ("第二章 乙", body)
            self.assertEqual(self.run_main(tool, *args), 0)
        self.assertTrue(self.raws()["0002.txt"].startswith("第2章 乙\n"))

    def test_shu69_restarted_numbering_and_shifted_positions(self):
        tool = load("mirrors/crawl_shu69_into.py")
        local = [{"title": t} for t in ("第1章 卷一开头", "第2章 b", "第1章 卷二开头", "第2章 d")]
        remote = [{**c, "url": f"u{i}"} for i, c in enumerate(local)]
        self.assertEqual([r["url"] for _, r in tool.map_by_number(local, remote)], ["u0", "u1", "u2", "u3"])
        local = [{"title": f"第{i}章 t{i}"} for i in range(1, 101)]
        remote = local[:10] + [local[11], local[10]] + local[12:]
        with contextlib.redirect_stdout(io.StringIO()):
            pairs = tool.map_positionally(local, remote)
        self.assertEqual([i for i, p in enumerate(pairs) if p is None], [10, 11])

    def test_deqixss_text_is_cleaned(self):
        tool = load("mirrors/fill_from_deqixss.py")
        page = "第2章 乙<br /><br />&ldquo;你怎幺了？&rdquo;<br /><br />请记住我们网站????最新<br /><br />(本章完)"
        self.assertEqual(tool.split_chapters(tool.paragraphs(page)), [("第2章 乙", ["“你怎么了？”"])])

    def test_deqixss_resumes_after_a_merged_page(self):
        tool = load("mirrors/fill_from_deqixss.py")
        gap = "<br /><br />"
        pages = {346: gap.join(["第346章 a", "正文一", "(本章完)", "第347章 b", "正文二"]),
                 348: gap.join(["第348章 c", "正文三"])}
        dump(self.path("plan.json"), [{"num": 346, "cid": 346}, {"num": 348, "cid": 348}])
        stage = self.path("stage")
        args = ("fetch", "--aid", "1", "--plan", self.path("plan.json"), "--stage", stage, "--expect", "3")
        with mock.patch.object(tool, "Session") as session:
            session.return_value.chapter.side_effect = lambda _aid, cid: pages[cid]
            self.assertEqual(self.run_main(tool, *args), 0)
            os.remove(os.path.join(stage, "0348.txt"))
            self.assertEqual(self.run_main(tool, *args), 0)

    def test_deqixss_apply_twice_inserts_once(self):
        tool = load("mirrors/fill_from_deqixss.py")
        self.book(["c1", "c2", "c3"])
        os.makedirs(self.path("stage"))
        with open(self.path("stage", "0002.txt"), "w", encoding="utf-8") as handle:
            handle.write("NEW\n　　n\n")
        args = ("apply", "--workdir", self.dir, "--stage", self.path("stage"), "--insert-at", "2")
        self.run_main(tool, *args)
        after = self.raws()
        self.assertEqual(self.titles(), ["c1", "NEW", "c2", "c3"])
        self.assertIn("BODY c2", after["0003.txt"])
        with self.assertRaises(SystemExit):
            self.run_main(tool, *args)
        self.assertEqual(self.raws(), after)

    def test_official_titles_are_checked_before_any_write(self):
        tool = load("mirrors/apply_official_meta.py")
        self.book(["第1章 a", "第2章 b", "第3章 c"])
        toc = self.path("toc.json")

        def official(*names):
            dump(toc, {"result": {"chapterList": [
                {"chapterViewList": [{"chapterName": n} for n in names]}]}})

        args = ("--workdir", self.dir, "--toc-json", toc, "--no-epub")
        official("第1章 甲", "第2章 乙", "第3章 丙")
        os.remove(self.path("raw", "0003.txt"))
        before = self.raws()
        with self.assertRaises(SystemExit):
            self.run_main(tool, *args)
        self.assertEqual(self.raws(), before)
        self.book(["第1章 a", "第2章 b", "第3章 c"])
        official("第2章 甲", "第3章 乙", "第4章 丙")
        with self.assertRaises(SystemExit):
            self.run_main(tool, *args)
        official("第1章 甲", "第2章 乙", "第3章 丙")
        self.run_main(tool, *args)
        self.assertEqual(self.titles(), ["第1章 甲", "第2章 乙", "第3章 丙"])
        self.assertIn("BODY 第1章 a", self.raws()["0001.txt"])


class Mianhuatang(ToolCase):
    def setUp(self):
        super().setUp()
        self.tool = load("mirrors/crawl_mianhuatang.py")
        self.fetched = []

    def crawl(self, *args, total=1, payload=""):
        toc = [{"ordernum": str(i), "title": f"第{i}章 x", "url": f"u{i}"} for i in (1, 2)]

        def pages(_session, url, title, _base):
            self.fetched.append(url)
            return title, [{"url": url, "title": title, "partial": "正文", "c": payload,
                            "page": 1, "total": total}]

        with mock.patch.object(self.tool, "new_session"), \
                mock.patch.object(self.tool, "fetch_toc", return_value=("书", "a", toc)), \
                mock.patch.object(self.tool, "fetch_chapter_pages", side_effect=pages):
            self.run_main(self.tool, "--workdir", self.dir, "--no-epub", "--delay", "0", *args)

    def test_a_second_run_fetches_nothing(self):
        self.crawl("--no-decode")
        self.fetched.clear()
        self.crawl("--no-decode")
        self.assertEqual(self.fetched, [])
        self.crawl("--no-decode", "--reset", "--from", "2")
        self.assertEqual(self.fetched, ["u2"])
        self.assertEqual(json.loads(read(self.path("progress.json"))), ["1", "2"])

    def test_a_chapter_missing_a_page_is_fetched_again_and_not_written(self):
        with open(self.path("decoder.js"), "w", encoding="utf-8") as handle:
            handle.write("")
        with self.assertRaises(SystemExit):
            self.crawl(total=2)
        self.assertEqual(self.raws(), {})
        self.assertEqual(json.loads(read(self.path("progress.json"))), [])

    def test_undecoded_text_is_reported(self):
        toc = [{"ordernum": "1", "title": "t"}]
        parts = {1: {"title": "t", "pages": [{"partial": "前半", "c": "X", "page": 1, "total": 1}]}}
        self.assertEqual(self.tool.build_raw(self.dir, toc, parts, {})[2], ["incomplete 1"])
        self.assertEqual(self.tool.build_raw(self.dir, toc, parts, {"1": "<p>后半</p>"})[0], 1)
        self.assertIn("后半", self.raws()["0001.txt"])

    def test_an_old_decoder_result_does_not_hide_a_crash(self):
        dump(self.path("decode_output.json"), {"3": "stale"})
        crash = mock.Mock(stderr="boom", returncode=3)
        with mock.patch.object(self.tool.subprocess, "run", return_value=crash), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(RuntimeError):
            self.tool.decode_parts(self.dir, {3: {"pages": [{"c": "X"}]}}, "node", "d.js")

    def test_story_lines_are_not_ads(self):
        story = ["他翻开最新章节，忽然明白了一切。", "“啊！”", "“啊！”"]
        self.assertEqual(self.tool.clean_lines(story), story)
        self.assertEqual(self.tool.clean_lines(["无弹窗，最新章节第一时间更新！", "最新章节！",
                                                "本章未完，请点击下一页继续阅读"]), [])


class EpubTools(ToolCase):
    def epub(self, name, count, tag):
        path = self.path(name)
        build_epub("书", "a", [{"title": f"第{i}章 {tag}", "paragraphs": [f"{tag}{i}"]}
                              for i in range(1, count + 1)], path)
        return path

    def test_realign_can_replace_the_translated_book(self):
        tool = load("epub/realign_translated.py")
        source, translated = self.epub("s.epub", 4, "src"), self.epub("t.epub", 3, "tr")
        self.assertEqual(self.run_main(tool, "--source", source, "--translated", translated, "--insert", "2"), 0)
        with zipfile.ZipFile(translated) as zf:
            texts = [zf.read(f"EPUB/chap_{i:04d}.xhtml").decode("utf-8") for i in range(1, 5)]
        for text, wanted in zip(texts, ("tr1", "src2", "tr2", "tr3")):
            self.assertIn(wanted, text)

    def test_joining_never_drops_an_image(self):
        tool = load("epub/join_wrapped_paragraphs.py")
        page = '<p>他说，</p><img src="a.jpg"/><p>好，</p>\n<p>走吧。</p>'
        self.assertEqual(tool.rewrite_html(page)[0], '<p>他说，</p><img src="a.jpg"/><p>好，走吧。</p>')

    def test_the_first_join_backup_is_kept(self):
        tool = load("epub/join_wrapped_paragraphs.py")
        path = self.epub("b.epub", 1, "他说，")
        for text in ("<p>一，</p><p>二</p>", "<p>三，</p><p>四</p>"):
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("c.xhtml", text)
            tool.process(path, True)
        with zipfile.ZipFile(path + ".bak") as zf:
            self.assertIn("一", zf.read("c.xhtml").decode("utf-8"))

    def test_splitting_at_br_closes_inline_tags(self):
        tool = load("epub/split_br_paragraphs.py")
        got = tool.split_paragraphs('<p><em class="x">aaaa<br/>bbbb</em> cc</p>', 3)[0]
        self.assertEqual(got, '<p><em class="x">aaaa</em></p><p><em class="x">bbbb</em> cc</p>')


class TtsTools(ToolCase):
    def store(self, chapters):
        """A cache holding one bundle per chapter, without a manifest."""
        self.root = self.path("tts")
        cache = tts_cache.TTSChapterCache(self.root)
        for ch in chapters:
            base = cache._base("V", "B", ch)
            os.makedirs(os.path.dirname(base), exist_ok=True)
            with open(base + ".mp3", "wb") as handle:
                handle.write(b"audio %d" % ch)
            dump(base + ".json", {"v": tts_cache._CACHE_VER, "book": "B", "voice": "V", "ch": ch, "sr": 48000,
                                  "items": {f"h{ch}": {"off": 0, "len": 4, "parts": [], "ok": 1}}})
        cache.close()

    def listed(self, rebuild=False):
        if rebuild:
            for suffix in ("", "-wal", "-shm"):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(os.path.join(self.root, "cache.sqlite3" + suffix))
        cache = tts_cache.TTSChapterCache(self.root)
        try:
            return {row["n"]: read(cache._base("V", "B", row["n"]) + ".mp3")
                    for row in cache.cached_chapters("B", "V")}
        finally:
            cache.close()

    def test_the_new_numbers_survive_a_manifest_rebuild(self):
        tool = load("tts/renumber_cache.py")
        self.store([1, 2, 3])
        self.assertEqual(self.run_main(tool, "--book", "B", "--root", self.root, "--insert", "2"), 0)
        wanted = {1: "audio 1", 3: "audio 2", 4: "audio 3"}
        self.assertEqual(self.listed(), wanted)
        self.assertEqual(self.listed(rebuild=True), wanted)

    def test_a_blocked_target_moves_nothing(self):
        tool = load("tts/renumber_cache.py")
        self.store([1, 2, 4])
        before = self.listed()
        cache = tts_cache.TTSChapterCache(self.root)
        stray = cache._base("V", "B", 3) + ".mp3"
        cache.close()
        os.makedirs(os.path.dirname(stray), exist_ok=True)
        with open(stray, "wb") as handle:
            handle.write(b"stray")
        with self.assertRaises(SystemExit):
            self.run_main(tool, "--book", "B", "--root", self.root, "--insert", "2")
        self.assertEqual(self.listed(), before)

    def test_a_failure_half_way_is_undone(self):
        tool = load("tts/renumber_cache.py")
        self.store([1, 2, 3])
        before = self.listed()
        real = tool._set_index_chapter
        calls = []

        def second_fails(path, ch):
            calls.append(ch)
            if len(calls) == 2:
                raise OSError("disk full")
            return real(path, ch)

        with mock.patch.object(tool, "_set_index_chapter", side_effect=second_fails), \
                self.assertRaises(OSError):
            self.run_main(tool, "--book", "B", "--root", self.root, "--insert", "2")
        self.assertEqual(self.listed(), before)
        self.assertEqual(self.listed(rebuild=True), before)

    def test_fix_index_repairs_an_older_renumbering(self):
        tool = load("tts/renumber_cache.py")
        self.store([1, 2])
        self.listed()
        cache = tts_cache.TTSChapterCache(self.root)
        index = cache._base("V", "B", 2) + ".json"
        cache.close()
        dump(index, {**json.loads(read(index)), "ch": 1})
        self.run_main(tool, "--book", "B", "--root", self.root, "--fix-index")
        self.assertEqual(sorted(self.listed(rebuild=True)), [1, 2])

    def test_only_audio_newer_than_the_scan_counts_as_repaired(self):
        tool = load("tts/rerender_cut_chapters.py")
        self.store([1])
        cache = tts_cache.TTSChapterCache(self.root)
        self.addCleanup(cache.close)
        made = os.path.getmtime(cache._base("V", "B", 1) + ".mp3")
        self.assertFalse(tool.already_rendered(cache, "B", "V", 1, made + 10))
        self.assertTrue(tool.already_rendered(cache, "B", "V", 1, made - 10))
        self.assertFalse(tool.already_rendered(cache, "B", "V", 2, made - 10))
        dump(self.path("list.json"), {"重燃.epub\x00Giọng": [3, 1]})
        self.assertEqual(tool.load_targets(self.path("list.json")), [("重燃.epub", "Giọng", [1, 3])])

    def test_the_scan_finds_library_books_and_writes_utf8(self):
        books, out = self.path("books"), self.path("new", "out.json")
        os.makedirs(books)
        text = "một hai ba bốn năm sáu bảy tám chín mười"
        build_epub("书", "a", [{"title": "Chương 1", "paragraphs": [text]}], os.path.join(books, "重燃.epub"))
        root = self.path("cache", "tts")
        cache = tts_cache.TTSChapterCache(root)
        base = cache._base("V", "重燃.epub", 1)
        os.makedirs(os.path.dirname(base))
        with open(base + ".mp3", "wb") as handle:
            handle.write(b"x")
        from webui.reader_book import parse_book
        doc = parse_book(os.path.join(books, "重燃.epub"))
        numbers = [n for n in range(1, len(doc.chapters) + 1) if any(
            text in (item.get("text") or "") for item in doc.chapter(n)["items"])]
        dump(base + ".json", {"v": tts_cache._CACHE_VER, "book": "重燃.epub", "voice": "V", "ch": numbers[0],
                              "sr": 48000, "items": {cache._para_hash(text): {
                                  "off": 0, "len": 1, "parts": [[0, 1, 4800]], "ok": 1}}})
        cache.warm_index()
        cache.close()
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env.update(PYTB_CACHE_DIR=self.path("cache"), PYTB_BOOKS_DIR=books, PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "tts", "scan_cut_pieces.py"),
                               "--out", out], cwd=self.dir, env=env, capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        self.assertEqual(json.loads(read(out)), {"重燃.epub\x00V": [numbers[0]]})


class NamesTool(ToolCase):
    def setUp(self):
        super().setUp()
        self.tool = load("maintenance/names_tool.py")

    def test_the_library_folder_is_searched(self):
        dump(self.path("b.epub.translated.rules.json"), {})
        with mock.patch.object(self.tool, "SEARCH_DIRS", (self.path("none"), self.dir)):
            self.assertEqual(self.tool.default_rules_path(), self.path("b.epub.translated.rules.json"))
        with mock.patch.object(self.tool, "SEARCH_DIRS", (self.path("none"),)):
            self.assertEqual(self.run_main(self.tool, takes_argv=True), 1)

    def test_merging_two_characters_keeps_relations_and_notes(self):
        rules = self.path("r.rules.json")
        dump(rules, {"characters": {
            "A Cũ": {"names": ["A"], "notes": "ghi chú tay",
                     "relations": {"Bé": {"type": "người yêu", "label": "x"}, "A Mới": {"type": "t", "label": ""}}},
            "A Mới": {"names": [], "notes": "có sẵn"}, "Bé": {"names": []}}})
        self.run_main(self.tool, "--rules", rules, "--rename", "A Cũ", "A Mới", takes_argv=True)
        merged = json.loads(read(rules))["characters"]["A Mới"]
        self.assertEqual(list(merged["relations"]), ["Bé"])
        self.assertEqual(merged["relations"]["Bé"]["type"], "người yêu")
        self.assertEqual(merged["notes"], "có sẵn\nghi chú tay")

    def test_a_short_untranslated_book_is_reported(self):
        rules, book = self.path("r.rules.json"), self.path("b.epub")
        dump(rules, {})
        build_epub("书", "a", [{"title": "x", "paragraphs": ["整章没有翻译"]}] * 5, book)
        self.assertGreaterEqual(self.tool.build_report(rules, book)["cjk_elsewhere"], 5)


class OtherTools(ToolCase):
    def test_print_publishes_nothing(self):
        tool = load("android/release_manifest.py")
        apk = self.path(f"py-translate-book-{tool.gradle_version()[1]}.apk")
        with open(apk, "wb") as handle:
            handle.write(b"x")
        with mock.patch.object(tool.paths, "APP_DIR", self.path("app")):
            self.assertEqual(self.run_main(tool, "--apk", apk, "--print", takes_argv=True), 0)
        self.assertEqual(json.loads(self.out.getvalue())["size"], 1)
        self.assertFalse(os.path.exists(self.path("app")))

    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "cryptography not installed")
    def test_a_reissued_certificate_keeps_the_ca_and_takes_names(self):
        from cryptography import x509
        tool = load("qa/make_lan_cert.py")
        with mock.patch.object(tool, "OUT", self.dir), \
                mock.patch.object(tool, "lan_addresses", return_value=["127.0.0.1"]):
            self.assertEqual(self.run_main(tool), 0)
            ca, cert = read(self.path("lan-ca.crt")), read(self.path("lan-cert.pem"))
            self.assertEqual(self.run_main(tool, "--force", "--host", "mypc.local"), 0)
            self.assertEqual(read(self.path("lan-ca.crt")), ca)
            self.assertNotEqual(read(self.path("lan-cert.pem")), cert)
            new = x509.load_pem_x509_certificate(read(self.path("lan-cert.pem")).encode())
            names = new.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            self.assertIn("mypc.local", names.get_values_for_type(x509.DNSName))
            new.verify_directly_issued_by(x509.load_pem_x509_certificate(ca.encode()))

    def test_a_failed_font_family_leaves_the_stylesheets(self):
        tool = load("fonts/build_fonts.py")
        with mock.patch.object(tool, "collect", return_value=("error", [], "HTTP 500")), \
                mock.patch.object(tool, "FONT_DIR", self.path("fonts")), \
                mock.patch.object(tool, "write_if_changed") as write:
            self.assertEqual(self.run_main(tool, takes_argv=True), 1)
        write.assert_not_called()

    def legado(self, rel="legado/legado_sweep.py"):
        """A legado tool; it rewraps sys.stdout on import, so give it a spare."""
        folder = os.path.join(ROOT, "tools", "legado")
        with mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO())), \
                mock.patch.object(sys, "path", [folder, *sys.path]):
            self.addCleanup(sys.modules.pop, "legado_sweep", None)
            return load(rel)

    def test_a_gbk_search_page_is_a_hit(self):
        tool = self.legado()
        page = mock.Mock(content=f"<a>{tool.FULL}</a>".encode("gbk"), status_code=200)
        source = {"bookSourceUrl": "https://a.test/book",
                  "searchUrl": '/s?q={{key}}&o={{(page-1)*20}},{"charset": "gbk"}'}
        with mock.patch.object(tool, "get_session") as session:
            session.return_value.get.return_value = page
            hit = tool.do_search(("a", source))
        self.assertIn(tool.FULL, hit["ctx"])
        quoted = urllib.parse.quote(tool.FULL.encode("gbk"))
        self.assertEqual(session.return_value.get.call_args.args[0],
                         f"https://a.test/s?q={quoted}&o=0")

    def test_a_book_source_expression_cannot_run_code(self):
        tool = self.legado()
        self.assertEqual(tool.expr_value("(page+1)*20", "k"), "40")
        self.assertEqual(tool.expr_value("().__class__.__base__.__subclasses__()", "k"), "k")

    def test_phase2_searches_for_the_title_it_was_given(self):
        tool = self.legado("legado/legado_phase2.py")
        dump(self.path("hits.json"), [{"name": "a", "srcUrl": "https://a.test"}])
        dump(self.path("src.json"), [
            {"bookSourceUrl": "https://a.test", "searchUrl": "/s?q={{key}}"}])
        page = mock.Mock(content='<a href="/b/1">新书(二)</a>'.encode())
        with mock.patch.object(tool, "HERE", self.dir), \
                mock.patch.object(tool, "SRC_FILE", self.path("src.json")), \
                mock.patch.object(tool, "get_session") as session:
            session.return_value.get.return_value = page
            self.run_main(tool, self.path("hits.json"), "新书(二)")
        self.assertIn(urllib.parse.quote("新书(二)", safe=""),
                      session.return_value.get.call_args.args[0])
        [found] = json.loads(read(tool.OUT))
        self.assertFalse(found["author_hit"])
        self.assertEqual(found["anchor_links"][0]["href"], "/b/1")

    def test_a_failed_source_download_keeps_the_collection(self):
        tool = self.legado("legado/legado_prep.py")
        dump(self.path("clean.json"), ["kept"])
        with mock.patch.object(tool, "OUT", self.path("clean.json")), \
                mock.patch.object(tool.requests, "get", side_effect=OSError("offline")):
            self.assertEqual(self.run_main(tool), 1)
        self.assertEqual(json.loads(read(self.path("clean.json"))), ["kept"])

    def test_decode_fq_uses_the_crawler_map_and_json_escapes(self):
        tool = load("fanqie/decode_fq.py")
        with open(self.path("r.html"), "w", encoding="utf-8") as handle:
            handle.write(r'{"content":"\u003cp\u003e\ue3e9\ud83d\ude00 a\\nb\u003c/p\u003e"}')
        paras, count = tool.decode_file(self.path("r.html"), tool.load_map())
        self.assertEqual((paras, count), (["在\U0001f600 a\\nb"], 1))

    def test_the_stray_p_scans_ignore_superscripts(self):
        book = self.path("b.epub")
        with zipfile.ZipFile(book, "w") as z:
            z.writestr("ok.xhtml", "<body><p>x<sup>2</sup> &lt;p&gt;</p></body>")
            z.writestr("bad.xhtml", "<body><p>x p&gt;</p></body>")
        for rel, call in (("qa/scan_pgt_epubs.py", "scan"), ("qa/roundtrip_pgt.py", "main")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                getattr(load(rel), call)(book)
            self.assertIn("bad.xhtml: 1", out.getvalue())
            self.assertNotIn("ok.xhtml", out.getvalue())


if __name__ == "__main__":
    unittest.main()
