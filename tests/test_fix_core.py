"""Regression tests for the translation-core bugs found in the 2026-12 audit.

Offline: a fake engine answers in-process, every file lives in a temp folder.
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bs4 import BeautifulSoup

from pytb import job
from pytb.checkpoint import checkpoint_info
from pytb.engines.base import TranslationEngine
from pytb.epub_utils import _merge_translated_document, save_epub
from pytb.global_rules import GlobalRulesManager
from pytb.html_utils import extract_html_content
from pytb.segmenter import (
    SegmentMapError,
    build_requests,
    parse_segment_output,
    segment_html,
)
from pytb.translate import chunks, segments
from pytb.translate.repair import RepairMixin
from pytb.translator import Translator

CONTAINER = (
    '<?xml version="1.0"?><container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
    '<rootfile full-path="OEBPS/content.opf" '
    'media-type="application/oebps-package+xml"/></rootfiles></container>'
)
NCX = (
    '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" '
    'version="2005-1"><head/><docTitle><text>t</text></docTitle><navMap/></ncx>'
)


def make_epub(path, names, title="Sách"):
    """A small EPUB whose package file is not at the zip root."""
    items = "".join(
        f'<item id="c{i}" href="{n}" media-type="application/xhtml+xml"/>'
        for i, n in enumerate(names)
    )
    refs = "".join(f'<itemref idref="c{i}"/>' for i in range(len(names)))
    opf = (
        '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
        'version="2.0" unique-identifier="i"><metadata '
        f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title>'
        f'<dc:identifier id="i">id-{title}</dc:identifier><dc:language>zh</dc:language>'
        f"</metadata><manifest>{items}<item id=\"ncx\" href=\"toc.ncx\" "
        'media-type="application/x-dtbncx+xml"/></manifest>'
        f'<spine toc="ncx">{refs}</spine></package>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/toc.ncx", NCX)
        for i, name in enumerate(names, start=1):
            z.writestr(
                f"OEBPS/{name}",
                f"<html><head><title>t</title></head><body><p>第{i}章他走进了房间。</p>"
                "</body></html>",
            )


class FakeEngine(TranslationEngine):
    """Answers every numbered line; ``answer(mode, text)`` overrides that."""

    def __init__(self, answer=None, to_lang="VI", tag="A"):
        super().__init__(from_lang="ZH", to_lang=to_lang)
        self.answer, self.tag, self.calls = answer, tag, []

    def translate(self, text):
        self.calls.append((self.prompt_mode, text))
        if self.answer:
            return self.answer(self.prompt_mode, text)
        body = re.search(r"<CURRENT_SEGMENTS>\n(.*)\n</CURRENT_SEGMENTS>", text, re.S)
        return re.sub(
            r"\*\*(\d+)\*\* 第(\d+).*",
            lambda m: f"**{m[1]}** Dịch {self.tag} chương {m[2]}.",
            body.group(1) if body else text,
        )


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fix_core_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for module in (chunks, segments, job):
            patcher = mock.patch.object(module.time, "sleep", lambda *_: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        # The review queue is a file in the working directory.
        review = mock.patch.object(
            chunks, "DEFAULT_MANUAL_REVIEW_FILE", os.path.join(self.tmp, "queue.jsonl")
        )
        review.start()
        self.addCleanup(review.stop)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def translate(self, html, engine, **options):
        translator = Translator(engine, **options)
        out = translator.translate_html(BeautifulSoup(html, "html.parser"))
        return re.search(r"<(body|div)>\n(.*)\n</\1>", out, re.S).group(2)


class TestRangesAndResume(TempCase):
    NAMES = [f"c{i}.xhtml" for i in range(1, 7)]

    def setUp(self):
        super().setUp()
        self.src, self.out = self.path("in.epub"), self.path("out.epub")
        make_epub(self.src, self.NAMES)

    def run_job(self, first, last, tag="A", engine="webai", engine_obj=None, **options):
        engine_obj = engine_obj or FakeEngine(tag=tag)
        job.run_translation(
            {"discord": {"enabled": False}}, input=options.pop("src", self.src),
            output=self.out, engine=engine, engine_obj=engine_obj,
            from_chapter=first, to_chapter=last, **options,
        )
        return engine_obj

    def tags(self):
        """Per chapter: the engine tag that translated it, or '-'."""
        with zipfile.ZipFile(self.out) as z:
            texts = [z.read(f"OEBPS/{n}").decode("utf-8") for n in self.NAMES]
        found = [re.search(r"Dịch (\w+) chương (\d+)", text) for text in texts]
        for number, match in enumerate(found, start=1):
            if match:
                self.assertEqual(int(match[2]), number)
        return "".join(m[1] if m else "-" for m in found)

    def ranges(self):
        return checkpoint_info(self.out)["done_ranges"]

    def test_a_later_range_keeps_the_finished_chapters(self):
        self.run_job(1, 2)
        self.run_job(5, 6, tag="B")
        self.assertEqual(self.tags(), "AA--BB")
        self.assertEqual(self.ranges(), [[1, 2], [5, 6]])

    def test_only_the_gaps_of_a_range_are_translated(self):
        self.run_job(2, 2)
        self.run_job(5, 5, tag="B")
        engine = self.run_job(1, 6, tag="C")
        self.assertEqual(self.tags(), "CACCBC")
        self.assertEqual(len(engine.calls), 4)
        self.assertEqual(self.ranges(), [[1, 6]])

    def test_an_explicit_redo_redoes_the_range_and_keeps_the_rest(self):
        for option in ("reset_checkpoint", "disable_resume"):
            with self.subTest(option):
                self.run_job(1, 6, reset_checkpoint=True)
                self.run_job(3, 4, tag="B", **{option: True})
                self.assertEqual(self.tags(), "AABBAA")
                self.assertEqual(self.ranges(), [[1, 6]])

    def test_an_interrupted_redo_resumes_where_it_stopped(self):
        self.run_job(1, 6)
        done = []

        def stop_after_one(event, data):
            if event == "chapter_done":
                done.append(data["chapter_number"])

        with self.assertRaises(Exception):
            self.run_job(3, 5, tag="B", reset_checkpoint=True,
                         progress_cb=stop_after_one, should_stop=lambda: bool(done))
        self.assertEqual(self.ranges(), [[1, 3], [6, 6]])
        self.run_job(3, 5, tag="C")
        self.assertEqual(self.tags(), "AABCCA")

    def test_another_engine_does_not_wipe_other_chapters(self):
        self.run_job(1, 3)
        self.run_job(4, 6, tag="B", engine="gemini")
        self.assertEqual(self.tags(), "AAABBB")

    def test_a_missing_checkpoint_does_not_wipe_other_chapters(self):
        self.run_job(1, 3)
        os.remove(self.out + ".checkpoint.json")
        self.run_job(4, 6, tag="B")
        self.assertEqual(self.tags(), "AAABBB")

    def test_a_different_book_is_not_mixed_in(self):
        self.run_job(1, 3)
        other = self.path("other.epub")
        make_epub(other, self.NAMES, title="Khác")
        self.run_job(4, 6, tag="B", src=other)
        self.assertEqual(self.tags(), "---BBB")
        self.assertEqual(self.ranges(), [[4, 6]])

    def test_a_deleted_output_starts_over(self):
        self.run_job(1, 3)
        os.remove(self.out)
        self.run_job(1, 6, tag="B")
        self.assertEqual(self.tags(), "BBBBBB")

    def test_an_unreadable_output_stops_the_job_untouched(self):
        self.run_job(1, 3)
        with open(self.out, "wb") as f:
            f.write(b"not a zip")
        with self.assertRaisesRegex(RuntimeError, "cannot read the existing output"):
            self.run_job(1, 6)
        with open(self.out, "rb") as f:
            self.assertEqual(f.read(), b"not a zip")

    def test_a_locked_output_is_waited_out(self):
        self.run_job(1, 3)
        real, tries = job.epub.read_epub, []

        def flaky(path, *args, **kwargs):
            if path == self.out:
                tries.append(path)
                if len(tries) < 3:
                    raise PermissionError(13, "locked")
            return real(path, *args, **kwargs)

        with mock.patch.object(job.epub, "read_epub", flaky):
            self.run_job(1, 6, tag="B")
        self.assertEqual(self.tags(), "AAABBB")

    def test_a_checkpoint_from_before_done_ranges(self):
        self.run_job(1, 3)
        path = self.out + ".checkpoint.json"
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        del data["done_ranges"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.run_job(1, 6, tag="B")
        self.assertEqual(self.tags(), "AAABBB")

    def test_openai_batch_in_segment_mode_saves_chapter_by_chapter(self):
        class Failing(FakeEngine):
            def supports_batch(self):
                return True

            def translate(self, text):
                if len(self.calls) == 3:
                    raise KeyError("boom")
                return super().translate(text)

        with self.assertRaises(KeyError):
            self.run_job(1, 6, engine="openai", engine_obj=Failing(), openai_batch=True)
        self.assertEqual(self.tags(), "AAA---")
        self.assertEqual(self.ranges(), [[1, 3]])


class TestSegmentParsing(TempCase):
    def test_numbers_in_the_text_are_not_markers(self):
        for value in ("Cửa phòng #404 đã đóng.", "Năm [2015] anh ở đây.",
                      "Hắn nói. [1] Rồi hắn đi."):
            with self.subTest(value):
                out = f"**1** Một.\n**2** {value}"
                self.assertEqual(parse_segment_output(out, [1, 2])[2], value)

    def test_joined_bracket_markers_are_still_caught(self):
        with self.assertRaises(SegmentMapError) as caught:
            parse_segment_output("[1] a [2] b", [1, 2])
        self.assertEqual(caught.exception.partial, {})

    def test_an_apostrophe_in_a_comment_hides_nothing(self):
        doc = segment_html("<div><!-- don't > edit --><p>他走了。</p></div>")
        self.assertEqual([s.core for s in doc.segments], ["他走了。"])
        self.assertEqual(doc.assemble({}), doc.content)

    def test_paragraphs_are_not_split_across_requests(self):
        doc = segment_html("<p>一<i>二</i>三</p><p>四<i>五</i>六</p>")

        def groups(cap):
            return ["".join(s.core for s in g)
                    for g in build_requests(doc.translatable, max_segments=cap)]

        self.assertEqual(groups(80), ["一二三四五六"])
        self.assertEqual(groups(5), ["一二三", "四五六"])
        self.assertEqual(groups(3), ["一二三", "四五六"])
        self.assertEqual(groups(2), ["一二", "三", "四五", "六"])


class TestHtmlExtraction(unittest.TestCase):
    def extract(self, body):
        soup = BeautifulSoup(f"<html><body>{body}</body></html>", "html.parser")
        return extract_html_content(soup, "<br>")

    def test_comments_and_escapes_survive(self):
        self.assertEqual(self.extract("<!-- ghi chú --><p>x</p>"), "<!-- ghi chú --><p>x</p>")
        self.assertEqual(self.extract("a &lt;b&gt; &amp; c"), "a &lt;b&gt; &amp; c")

    def test_line_breaks(self):
        self.assertEqual(self.extract("<p>quick\n  brown</p>\n<p>fox</p>"),
                         "<p>quick brown</p><p>fox</p>")
        self.assertEqual(self.extract("Hello <i>big</i>\nworld"), "Hello <i>big</i> world")
        self.assertEqual(self.extract("<p>他走\n了。</p>"), "<p>他走了。</p>")


class TestSegmentPipeline(TempCase):
    HTML = "<body><p>他走进了那个房间。</p></body>"

    def test_the_segment_wrapper_is_the_one_sent(self):
        engine = FakeEngine(lambda mode, text: "**1** Hắn vào phòng.")
        translator = Translator(engine)
        translator._translate_segment_group(
            segment_html("<p>他走进了。</p>").segments, chapter_rules="R",
            previous_translated=None, next_source=["x"], chunk_index=1,
            total_chunks=1, chapter_number=1, chapter_file_name=None,
            chapter_title=None, should_stop=None,
        )
        self.assertIn("<CURRENT_SEGMENTS>", engine.calls[0][1])
        self.assertNotIn("HTML LOCK", engine.calls[0][1])

    def test_handoff_does_not_bring_markup_back(self):
        engine = FakeEngine(lambda mode, text: (
            "**1** <p>Hắn vào phòng.</p>" if mode == "segments" else "<p>Hắn vào phòng.</p>"
        ))
        self.assertEqual(self.translate(self.HTML, engine), "<p>Hắn vào phòng.</p>")

    def test_a_sentence_still_cut_after_handoff_is_queued(self):
        engine = FakeEngine(
            lambda mode, text: "**1** Hắn bước" if mode == "segments" else "Hắn bước"
        )
        self.assertEqual(self.translate(self.HTML, engine), "<p>Hắn bước</p>")
        with open(self.path("queue.jsonl"), encoding="utf-8") as f:
            self.assertIn("mid-sentence", f.read())

    def test_a_bad_batch_answer_is_translated_again(self):
        class Batch(FakeEngine):
            def supports_batch(self):
                return True

            def translate_batch(self, texts):
                self.batch = texts
                return [re.search(r"<p>.*</p>", text).group(0) for text in texts]

        engine = Batch(lambda mode, text: "<p>Hắn vào phòng.</p>")
        out = Translator(
            engine, segment_mode=False, split_tag="</p>"
        ).translate_book_html_batch(
            [BeautifulSoup(self.HTML, "html.parser")], chapter_numbers=[7]
        )
        self.assertIn("<p>Hắn vào phòng.</p>", out[0])
        self.assertEqual(len(engine.calls), 1)

    def test_han_targets_are_not_a_leak(self):
        answer = "彼は静かに部屋に入った。"
        for lang, rejected in (("Japanese", False), ("zh-CN", False), ("VI", True)):
            translator = Translator(FakeEngine(to_lang=lang))
            self.assertEqual(
                translator._has_untranslated_content("He walked in quietly.", answer),
                rejected, lang)

    def test_sup_is_not_a_mangled_paragraph_close(self):
        out = "<p>Đoạn<sup>1</sup> này.p>"
        self.assertEqual(RepairMixin._normalize_model_output(out, "<p>段</p>"),
                         "<p>Đoạn<sup>1</sup> này.</p>")

    def test_zero_cjk_ratio_is_a_setting(self):
        self.assertEqual(Translator(FakeEngine(), max_cjk_ratio=0).max_cjk_ratio, 0)
        self.assertEqual(Translator(FakeEngine(), max_cjk_ratio=None).max_cjk_ratio, 0.2)


class TestEngines(unittest.TestCase):
    def test_a_base_url_with_the_version_in_it(self):
        import http.client
        from pytb.engines.compatible import OpenAICompatibleEngine

        for base in ("https://x.test/openai/v1", "https://x.test/openai/"):
            engine = OpenAICompatibleEngine(base, model="m", from_lang="ZH", to_lang="VI")
            engine._opener = mock.Mock()
            engine._opener.open.side_effect = http.client.IncompleteRead(b"")
            with self.assertRaises(RuntimeError):
                engine.translate("x")
            request = engine._opener.open.call_args[0][0]
            self.assertEqual(request.full_url, "https://x.test/openai/v1/chat/completions")

    def test_openai_errors_are_retryable(self):
        import openai
        from pytb.engines.openai_engine import OpenAIEngine

        engine = OpenAIEngine(api_key="x", from_lang="ZH", to_lang="VI")
        engine.client = mock.Mock()
        engine.client.chat.completions.create.side_effect = openai.OpenAIError("x")
        with self.assertRaises(RuntimeError):
            engine.translate("x")

    def test_gemini_gets_the_prompt_of_the_current_mode(self):
        try:
            from pytb.engines import gemini_engine
        except ImportError as error:
            self.skipTest(str(error))
        with mock.patch.object(gemini_engine.genai, "GenerativeModel") as model:
            model.return_value.generate_content.return_value.text = "ok"
            engine = gemini_engine.GeminiEngine(api_key="x", from_lang="ZH", to_lang="VI")
            engine.set_prompt_mode("segments")
            self.assertEqual(engine.translate("x"), "ok")
            self.assertIn("SEGMENT CONTRACT", model.call_args.kwargs["system_instruction"])
            engine.set_prompt_mode("html")
            engine.translate("x")
            self.assertNotIn("SEGMENT CONTRACT", model.call_args.kwargs["system_instruction"])
            model.return_value.generate_content.side_effect = ValueError("blocked")
            with self.assertRaises(RuntimeError):
                engine.translate("x")


class TestEpubSave(TempCase):
    def test_same_file_name_in_two_folders(self):
        names = ["index.html", "p1/index.html", "p2/index.html"]
        src, out = self.path("in.epub"), self.path("out.epub")
        make_epub(src, names)
        book = job.epub.read_epub(src)
        for item in job.iter_chapters(book):
            item.content = f"<html><body><p>{item.file_name}</p></body></html>".encode()
        image = job.epub.EpubItem(uid="im", file_name="images/x.jpg",
                                  media_type="image/jpeg", content=b"x")
        book.add_item(image)
        save_epub(book, out, source_path=src)
        with zipfile.ZipFile(out) as z:
            for name in names:
                self.assertIn(f"<p>{name}</p>", z.read(f"OEBPS/{name}").decode())
            self.assertIn("OEBPS/images/x.jpg", z.namelist())
            self.assertIn('href="images/x.jpg"', z.read("OEBPS/content.opf").decode())

    def test_svg_names_keep_their_case(self):
        svg = '<svg viewBox="0 0 1 1"><linearGradient id="g"></linearGradient></svg>'
        original = f"<html><body>{svg}<p>x</p></body></html>"
        out = _merge_translated_document(original, original.lower()).decode()
        self.assertIn(svg, out)


class TestRules(TempCase):
    def manager(self, load=False):
        manager = GlobalRulesManager(self.path("r.rules.json"))
        if load:
            manager.load()
        return manager

    def names(self, manager):
        return [entry["canonical"] for entry in manager.glossary]

    def edit(self, change, encoding="utf-8"):
        path = self.path("r.rules.json")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding=encoding) as f:
            f.write(change(text))
        os.utime(path, (1, 1))

    def test_a_byte_order_mark_is_fine(self):
        manager = self.manager()
        manager.add_glossary_entry("Trần Trứ", cn="陈着")
        manager.save()
        self.edit(lambda text: text, "utf-8-sig")
        self.assertEqual(self.names(self.manager(load=True)), ["Trần Trứ"])

    def test_a_broken_file_is_kept_aside(self):
        manager = self.manager()
        manager.add_glossary_entry("Trần Trứ", cn="陈着")
        manager.save()
        self.edit(lambda text: text + ",")
        fresh = self.manager(load=True)
        fresh.save()
        kept = [n for n in os.listdir(self.tmp) if ".corrupt-" in n]
        self.assertEqual(len(kept), 1)
        with open(self.path(kept[0]), encoding="utf-8") as f:
            self.assertIn("Trần Trứ", f.read())

    def test_a_file_that_cannot_be_opened_is_not_replaced(self):
        manager = self.manager()
        manager.add_glossary_entry("Trần Trứ", cn="陈着")
        manager.save()
        locked = self.manager()
        with mock.patch.object(locked, "_read_file", side_effect=PermissionError(13, "x")):
            locked.load()
        locked.save()
        self.assertEqual(self.names(self.manager(load=True)), ["Trần Trứ"])

    def test_a_hand_edit_wins_without_losing_what_was_learned(self):
        manager = self.manager()
        manager.add_glossary_entry("Trần Trứ", cn="陈着")
        manager.add_glossary_entry("Xoá Tôi", cn="删我")
        manager.save()

        def drop(text):
            data = json.loads(text)
            data["name_glossary"] = data["name_glossary"][:1]
            return json.dumps(data, ensure_ascii=False)

        self.edit(drop)
        manager.add_glossary_entry("Hoàng Bách Hàm", cn="黄柏涵")
        manager.save()
        self.assertEqual(self.names(manager), ["Trần Trứ", "Hoàng Bách Hàm"])

    def test_names_that_differ_by_tone_are_two_people(self):
        manager = self.manager()
        manager.merge_from_analysis(
            "1) Characters: 陈河=Trần Hà, 陈夏=Trần Hạ\n2) Address rules:\n"
            "陈夏 -> 陈河: anh", 1, source_text="陈河 陈夏")
        manager.sanitize()
        self.assertEqual(self.names(manager), ["Trần Hà", "Trần Hạ"])
        self.assertEqual(sorted(manager.state.characters), ["Trần Hà", "Trần Hạ"])
        self.assertEqual(manager.mapping(), {})
        self.assertEqual(manager.canonical_name("陈夏"), "Trần Hạ")
        # A spelling variant without another Chinese name still folds.
        manager.add_glossary_entry("Trân Hạ", cn="陈夏")
        self.assertEqual(len(manager.glossary), 2)

    def test_rules_on_the_heading_line(self):
        manager = self.manager()
        manager.merge_from_analysis(
            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
            "2) Address rules: Trần Trứ -> Hoàng Bách Hàm: mày; "
            "Hoàng Bách Hàm -> Trần Trứ: tao\n"
            "3) Narration: tôi / cậu\n4) Default fallback: tôi\n"
            "5) Relationships: Trần Trứ -> Hoàng Bách Hàm: bạn thân", 1)
        state = manager.state
        entry = state.characters["Trần Trứ"]
        self.assertEqual(entry.calls, {"Hoàng Bách Hàm": "mày"})
        self.assertEqual(entry.relations["Hoàng Bách Hàm"]["type"], "bạn thân")
        self.assertEqual(state.characters["Hoàng Bách Hàm"].calls, {"Trần Trứ": "tao"})
        self.assertEqual(list(state.narration_defaults.values()), ["tôi / cậu"])

    def test_a_long_narration_block_respects_the_budget(self):
        manager = self.manager()
        manager.state.fallback = "tôi"
        manager.state.narration_defaults = {f"Nhân vật {i}": "hắn" for i in range(100)}
        self.assertLessEqual(len(manager.to_prompt_text(budget=500)), 500)

    def test_every_pending_name_is_asked_eventually(self):
        engine = FakeEngine()
        engine.asked = []
        engine.repair_names = lambda names, _: engine.asked.extend(names) or ""
        translator = Translator(engine, global_rules_path=self.path("r.rules.json"))
        for i in range(20):
            translator.global_rules.add_pending(f"名{i}字")
        for _ in range(3):
            translator._maybe_repair_pending_names("x")
        self.assertEqual(len(engine.asked), 20)


if __name__ == "__main__":
    unittest.main()
