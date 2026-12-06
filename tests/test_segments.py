"""Offline tests for segment mode (translate text, never HTML).

Covers:
  S-1 : segment_html leaves the markup byte-identical and skips <script>/<style>
  S-2 : non-prose runs (whitespace, numbers, entities) are not translated
  S-3 : build_requests respects both caps and cuts at block boundaries
  S-4 : parse_segment_output accepts the shapes models actually return and
        reports missing / extra / duplicate / empty ids
  S-5 : assemble() is a pure substitution (round-trip is lossless)
  S-6 : Translator end-to-end — HTML intact, only text replaced
  S-7 : only the broken ids are re-requested
  S-8 : a segment that never maps is handed to the chunk pipeline
"""
import contextlib
import io
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bs4 import BeautifulSoup

from pytb.engines.base import TranslationEngine
from pytb.segmenter import (
    Segment,
    SegmentMapError,
    build_payload,
    build_requests,
    is_translatable,
    parse_segment_output,
    segment_html,
)
from pytb.translate.common import SEGMENT_TRANSPORT_MAX_ATTEMPTS
from pytb.translator import Translator


class TestSegmentHtml(unittest.TestCase):
    def test_markup_is_preserved_byte_for_byte(self):
        html = (
            '<div class="x"><p>你好</p><p>他说<span id="s1">世界</span>很好</p>'
            '<img src="a.png" title="a>b"/><br/>尾</div>'
        )
        doc = segment_html(html)
        # Round-trip with the source text itself must be lossless.
        self.assertEqual(doc.assemble({seg.id: seg.core for seg in doc.segments}), html)

    def test_script_and_style_content_is_not_translated(self):
        html = "<div><p>故事</p><script>var t = 'not prose';</script>" \
               "<style>p { color: red; }</style></div>"
        doc = segment_html(html)
        texts = [seg.core for seg in doc.translatable]
        self.assertEqual(texts, ["故事"])

    def test_entities_and_numbers_are_not_translatable(self):
        for text in ("   ", "&nbsp;", "1985", "3.14 — 42", "", "\n\t "):
            with self.subTest(text=text):
                self.assertFalse(is_translatable(text))
        for text in ("你好", "Hello", "café 42"):
            with self.subTest(text=text):
                self.assertTrue(is_translatable(text))

    def test_block_flag_marks_paragraph_starts(self):
        doc = segment_html("<p>一</p><p>二</p><div>三</div>")
        self.assertTrue(all(seg.starts_block for seg in doc.translatable))


class TestBuildRequests(unittest.TestCase):
    def _segments(self, count, text="x" * 100):
        return [
            Segment(id=index + 1, text=text, starts_block=True)
            for index in range(count)
        ]

    def test_respects_max_segments(self):
        groups = build_requests(self._segments(10), max_chars=10 ** 6, max_segments=3)
        self.assertEqual([len(group) for group in groups], [3, 3, 3, 1])

    def test_respects_max_chars(self):
        groups = build_requests(self._segments(6), max_chars=500, max_segments=100)
        for group in groups:
            self.assertLessEqual(len(build_payload(group)), 500 + 200)
        self.assertEqual(sum(len(group) for group in groups), 6)

    def test_every_segment_appears_exactly_once(self):
        groups = build_requests(self._segments(25), max_chars=1000, max_segments=4)
        ids = [seg.id for group in groups for seg in group]
        self.assertEqual(ids, list(range(1, 26)))

    def test_no_loop_on_single_giant_segment(self):
        segments = [Segment(id=1, text="y" * 9000, starts_block=True)]
        groups = build_requests(segments, max_chars=500, max_segments=10)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0][0].id, 1)


class TestParseSegmentOutput(unittest.TestCase):
    def test_plain_object(self):
        out = '{"segments":[{"id":1,"text":"a"},{"id":2,"text":"b"}]}'
        self.assertEqual(parse_segment_output(out, [1, 2]), {1: "a", 2: "b"})

    def test_markdown_fence(self):
        out = '```json\n{"segments":[{"id":1,"text":"a"}]}\n```'
        self.assertEqual(parse_segment_output(out, [1]), {1: "a"})

    def test_prose_around_json(self):
        out = 'Sure, here it is:\n[{"id":1,"text":"a"},{"id":2,"text":"b"}]\nHope it helps!'
        self.assertEqual(parse_segment_output(out, [1, 2]), {1: "a", 2: "b"})

    def test_id_keyed_object(self):
        self.assertEqual(
            parse_segment_output('{"1":"a","2":"b"}', [1, 2]), {1: "a", 2: "b"}
        )

    def test_line_format_fallback(self):
        self.assertEqual(
            parse_segment_output("1: xin chào\n2: tạm biệt", [1, 2]),
            {1: "xin chào", 2: "tạm biệt"},
        )

    def test_missing_and_extra_ids_are_reported(self):
        out = '{"segments":[{"id":1,"text":"a"},{"id":3,"text":"c"}]}'
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output(out, [1, 2])
        error = ctx.exception
        self.assertEqual(error.missing, [2])
        self.assertEqual(error.extra, [3])
        self.assertEqual(error.retry_ids(), [2])
        # the good entry is kept so the caller only re-asks for id 2
        self.assertEqual(error.partial, {1: "a"})

    def test_duplicate_and_empty_ids_are_reported(self):
        out = '{"segments":[{"id":1,"text":"a"},{"id":1,"text":"b"},' \
              '{"id":2,"text":"  "}]}'
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output(out, [1, 2])
        self.assertEqual(ctx.exception.duplicates, [1])
        self.assertEqual(ctx.exception.empty, [2])

    def test_html_in_a_value_is_rejected(self):
        out = '{"segments":[{"id":1,"text":"<p>a</p>"}]}'
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output(out, [1])
        self.assertEqual(ctx.exception.invalid, [1])

    def test_garbage_raises(self):
        with self.assertRaises(SegmentMapError):
            parse_segment_output("I cannot do that.", [1])


class TestNumberedFormat(unittest.TestCase):
    """The wire format is ``**N** text`` — the count must be verified.

    Losing the numbers is the failure mode that silently corrupts a book, so
    every shape that does not carry exactly one block per requested id has to
    be rejected (and therefore retried with a bounded budget).
    """

    def test_payload_is_one_marker_line_per_segment(self):
        payload = build_payload(
            [Segment(id=1, text=" 你好 "), Segment(id=2, text="再见")]
        )
        self.assertEqual(payload, "**1** 你好\n**2** 再见")
        self.assertEqual(len(payload.splitlines()), 2)

    def test_json_payload_is_still_available(self):
        payload = build_payload([Segment(id=1, text="你好")], as_json=True)
        self.assertIn('"segments"', payload)

    def test_marker_variants_are_accepted(self):
        expected = {1: "a", 2: "b"}
        for out in (
            "**1** a\n**2** b",
            "**1:** a\n**2:** b",
            "[1] a\n[2] b",
            "#1 a\n#2 b",
            "1. a\n2. b",
            "1) a\n2) b",
            "1: a\n2: b",
            "1 - a\n2 - b",
            "```\n**1** a\n**2** b\n```",
            "Here you go:\n**1** a\n**2** b",
            "**2** b\n**1** a",                     # order does not matter
            "**1** a\n**2** b\n",
        ):
            with self.subTest(out=out):
                self.assertEqual(parse_segment_output(out, [1, 2]), expected)

    def test_wrapped_line_continues_the_same_segment(self):
        out = "**1** một câu rất\ndài xuống dòng\n**2** hai"
        self.assertEqual(
            parse_segment_output(out, [1, 2]),
            {1: "một câu rất dài xuống dòng", 2: "hai"},
        )

    def test_number_at_line_start_is_text_not_a_marker(self):
        # A year far outside the requested id range must not split a segment.
        out = "**1** Năm 1990. Tôi ra đời\n**2** 1991. Năm sau"
        self.assertEqual(
            parse_segment_output(out, [1, 2]),
            {1: "Năm 1990. Tôi ra đời", 2: "1991. Năm sau"},
        )

    def test_lost_numbers_are_rejected_not_silently_zipped(self):
        # The model translated everything but dropped the numbering: mapping by
        # position would look fine and corrupt the chapter, so it must fail.
        out = "Xin chào\nThế giới"
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output(out, [1, 2])
        self.assertEqual(ctx.exception.missing, [1, 2])
        self.assertEqual(ctx.exception.retry_ids(), [1, 2])
        self.assertEqual(ctx.exception.partial, {})

    def test_count_mismatch_is_rejected_even_when_ids_are_valid(self):
        # Two paragraphs merged into one line: id 2 is simply gone.
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output("**1** a", [1, 2])
        self.assertIn("expected 2 numbered blocks, got 1", str(ctx.exception))
        self.assertEqual(ctx.exception.missing, [2])
        self.assertEqual(ctx.exception.retry_ids(), [2])
        self.assertEqual(ctx.exception.partial, {1: "a"})

    def test_extra_block_is_rejected(self):
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output("**1** a\n**2** b\n**3** c", [1, 2])
        self.assertEqual(ctx.exception.extra, [3])
        self.assertEqual(ctx.exception.partial, {1: "a", 2: "b"})

    def test_repeated_block_is_rejected(self):
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output("**1** a\n**1** b\n**2** c", [1, 2])
        self.assertEqual(ctx.exception.duplicates, [1])

    def test_empty_and_html_values_are_rejected(self):
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output("**1** a\n**2**", [1, 2])
        self.assertEqual(ctx.exception.missing, [2])
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output("**1** <b>a</b>\n**2** b", [1, 2])
        self.assertEqual(ctx.exception.invalid, [1])

    def test_count_is_checked_for_a_large_request(self):
        ids = list(range(1, 41))
        lines = [f"**{i}** texte {i}" for i in ids]
        self.assertEqual(len(parse_segment_output("\n".join(lines), ids)), 40)
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output("\n".join(lines[:-1]), ids)
        self.assertEqual(ctx.exception.missing, [40])


class TestJoinedAndStrayMarkers(unittest.TestCase):
    """A marker written mid-line used to corrupt a chapter (job c803063f).

    The model joins blocks (``…đã chứ**110** Trịnh Hạo …``) or restarts its
    numbering (``**1** …`` again, ``**234**`` for a chapter number).  A marker
    is only a marker at the start of a line, so the next block was appended to
    the previous value: the text was duplicated at the wrong place and the
    ``**N**`` prefix was printed in the book.
    """

    def test_marker_in_the_middle_of_a_line_starts_a_new_segment(self):
        out = "**1** một\n**2** hai**3** ba"
        self.assertEqual(
            parse_segment_output(out, [1, 2, 3]),
            {1: "một", 2: "hai", 3: "ba"},
        )

    def test_joined_blocks_are_detected_as_duplicates(self):
        # A restart of the numbering: the second copy of id 1 is glued to the
        # tail of id 2, and its value is a cut-off sentence.
        out = "**1** Chương 16: Nữ sinh\n**2** Khoảng thời**1** Chương 16: Nữ sinh"
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output(out, [1, 2])
        self.assertEqual(ctx.exception.duplicates, [1])
        self.assertNotIn(1, ctx.exception.partial)

    def test_chapter_number_marker_is_dropped_instead_of_printed(self):
        # The chapter number is far outside the requested ids; it is not a
        # segment marker, but it must not survive as text either.
        out = "**1** Chương 234: Lớp của tôi\n**2** Cô ấy nói\n**234** Chương 234: Lớp của tôi"
        value = parse_segment_output(out, [1, 2])
        self.assertEqual(value[1], "Chương 234: Lớp của tôi")
        self.assertTrue(value[2].startswith("Cô ấy nói"))
        self.assertNotIn("**", value[2])

    def test_a_finished_value_never_contains_a_marker(self):
        # JSON answers bypass the numbered parser, so the residue check is the
        # only thing standing between a marker and the page.
        out = json.dumps({"segments": [{"id": 1, "text": "a **7** b"}]})
        with self.assertRaises(SegmentMapError) as ctx:
            parse_segment_output(out, [1])
        self.assertEqual(ctx.exception.invalid, [1])

    def test_real_joined_answer_splits_without_glue(self):
        out = (
            "**111** Trần Trứ cười hì hì an ủi: \"Đừng vội đã chứ"
            "**110** Trịnh Hạo nhớ tới sức ảnh hưởng của Trần Trứ trong tập thể này,"
            " liền vội vàng giải thích với Trần Trứ trước.\n"
            "**112** \"Cảm ơn anh Trứ.\""
        )
        value = parse_segment_output(out, [110, 111, 112])
        # The joined block is split instead of being appended to 111, and no
        # marker survives.  The cut sentence left behind on 111 is caught by
        # the truncation check in the translator (see test_translator).
        self.assertEqual(
            value[110],
            "Trịnh Hạo nhớ tới sức ảnh hưởng của Trần Trứ trong tập thể này, "
            "liền vội vàng giải thích với Trần Trứ trước.",
        )
        self.assertEqual(value[111], 'Trần Trứ cười hì hì an ủi: "Đừng vội đã chứ')
        for text in value.values():
            self.assertNotIn("**", text)


def numbered_request(text: str) -> list:
    """Read the ``**N** text`` request the translator sends (test helper)."""
    body = text.split("Input:")[-1]
    rows = []
    for line in body.splitlines():
        match = re.match(r"^\*\*(\d+)\*\*\s*(.*)$", line.strip())
        if match:
            rows.append((int(match.group(1)), match.group(2)))
    return rows


_CJK_ANY = re.compile(r"[㐀-䶿一-鿿豈-﫿]")


def vi_of(text: str) -> str:
    """Latin-only stand-in translation used by the fake engines.

    Real answers translate; these engines echo the source, and the CJK-leak
    guard now rejects an echo, so the Chinese is romanised first (the shape and
    the character count stay, which is all the id-mapping tests check).
    """
    return _CJK_ANY.sub(lambda m: chr(0x61 + ord(m.group()) % 26), text)


class _SegmentEngine(TranslationEngine):
    """Answers segment requests in the numbered format the prompt asks for."""

    def __init__(self, marker="VI", drop_first_time=None, refuse_ids=(), answer=None):
        super().__init__(from_lang="zh", to_lang="vi")
        self.marker = marker
        self.drop_first_time = drop_first_time
        self.refuse_ids = set(refuse_ids)
        self.answer = answer        # callable(rows, call_number) -> answer text
        self.calls = 0
        self.payloads = []
        self.modes = []
        self.requests = []

    def translate(self, text):
        self.calls += 1
        self.modes.append(self.prompt_mode)
        rows = numbered_request(text)
        if not rows:
            # Plain-text handoff from the chunk pipeline.
            return f"{self.marker}_PLAIN:{text.strip()}"
        self.requests.append(rows)
        self.payloads.append([seg_id for seg_id, _ in rows])
        if self.answer is not None:
            return self.answer(rows, self.calls)
        dropped = self.drop_first_time if self.calls == 1 else None
        lines = []
        for seg_id, seg_text in rows:
            if seg_id in self.refuse_ids or seg_id == dropped:
                continue
            lines.append(f"**{seg_id}** {self.marker}:{vi_of(seg_text)}")
        return "\n".join(lines)


class _JsonEngine(_SegmentEngine):
    """The JSON answer shape must keep working (older/other prompts)."""

    def translate(self, text):
        self.calls += 1
        self.modes.append(self.prompt_mode)
        rows = numbered_request(text)
        if not rows:
            return f"{self.marker}_PLAIN:{text.strip()}"
        self.requests.append(rows)
        self.payloads.append([seg_id for seg_id, _ in rows])
        return json.dumps(
            {
                "segments": [
                    {"id": seg_id, "text": f"{self.marker}:{vi_of(seg_text)}"}
                    for seg_id, seg_text in rows
                ]
            },
            ensure_ascii=False,
        )


class _LeakGuardEngine(_SegmentEngine):
    """Answers correctly and records every string it is sent.

    Every call type the translator can make is intercepted so a test can
    assert that no request ever carries markup.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.seen = []

    def translate(self, text):
        self.seen.append(("translate", text))
        if _HTML_IN_TEXT.search(text):
            # Legacy mode sends markup on purpose; answer like a real model so
            # the untranslated/echo guard does not retry forever.
            return "Bản dịch " + re.sub(r"[一-鿿]+", "chữ việt", text)
        return super().translate(text)

    def analyze_chapter_consistency(self, chapter_excerpt):
        self.seen.append(("analyze", chapter_excerpt))
        return "1) Characters: 陈着=Trần Trứ, 黄柏涵=Huỳnh Bách Hàm\n2) Address rules:\n"

    def repair_names(self, pending_names, excerpt):
        self.seen.append(("repair", excerpt))
        return "\n".join(f"{name} -> 陈着 = Trần Trứ" for name in pending_names)


_HTML_IN_TEXT = re.compile(r"<\s*(?:p|div|span|h[1-6]|br|b|i|em|strong|a|img|table|tr|td)\b", re.IGNORECASE)


class TestNoHtmlReachesTheModel(unittest.TestCase):
    """The promise of segment mode: not one tag in any request.

    The translation call is not the only one — chapter rule analysis and the
    pinyin name repair also receive chapter text, and both used to get the raw
    chapter with ``<h2>``/``<p>`` in it.
    """

    HTML = (
        '<h2>第4章、家</h2><p>下车前调戏了一下黄柏涵，陈着的心情很愉悦。</p>'
        '<p>“妈。”</p><p>毛晓琴取出刚刚热好的牛奶面包。</p>'
        '<div class="note"><span>一条注释</span></div>'
    )

    def _run(self, **consistency):
        engine = _LeakGuardEngine()
        t = Translator(engine, consistency_config=consistency)
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                chapter_number=4,
            )
        return engine, t, out

    def test_every_request_is_markup_free(self):
        engine, _t, _out = self._run(enabled=True)
        kinds = {kind for kind, _text in engine.seen}
        self.assertIn("translate", kinds)
        self.assertIn("analyze", kinds)          # analysis did run
        for kind, text in engine.seen:
            with self.subTest(kind=kind):
                self.assertIsNone(
                    _HTML_IN_TEXT.search(text),
                    f"{kind} request still carries a tag: "
                    f"{_HTML_IN_TEXT.search(text).group(0) if _HTML_IN_TEXT.search(text) else ''}",
                )

    def test_analysis_still_gets_the_chapter_text(self):
        engine, _t, _out = self._run(enabled=True)
        analysis = [text for kind, text in engine.seen if kind == "analyze"][0]
        self.assertIn("下车前调戏了一下黄柏涵", analysis)
        self.assertIn("第4章、家", analysis)       # heading text is kept
        self.assertIn("一条注释", analysis)
        self.assertNotIn("<", analysis)

    def test_analysis_excerpt_is_capped(self):
        engine = _LeakGuardEngine()
        t = Translator(engine, consistency_config={"analysis_max_chars": 1200})
        t._analysis_excerpt("<p>" + ("字" * 5000) + "</p>")
        engine.seen.clear()
        excerpt = t._analysis_excerpt("<p>" + ("字" * 5000) + "</p>")
        self.assertLessEqual(len(excerpt), 1200)

    def test_legacy_mode_still_sends_markup(self):
        # The opt-out path is unchanged: it translates HTML chunks on purpose.
        engine = _LeakGuardEngine()
        t = Translator(engine, consistency_config={}, max_tries=1)
        t.segment_mode = False
        with mock.patch("time.sleep"), mock.patch("logging.warning"),                 mock.patch("logging.error"), contextlib.redirect_stderr(io.StringIO()):
            t.translate_html(
                BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                chapter_number=4,
            )
        translate_inputs = [text for kind, text in engine.seen if kind == "translate"]
        self.assertTrue(translate_inputs)
        self.assertTrue(any(_HTML_IN_TEXT.search(text) for text in translate_inputs))


class TestTranslatorSegmentMode(unittest.TestCase):
    HTML = (
        "<div><p>第一章 你好</p><p>他说<span id=\"k1\">世界</span>很好</p>"
        "<p>第三段</p></div>"
    )

    def test_html_is_intact_and_only_text_is_replaced(self):
        engine = _JsonEngine()
        t = Translator(engine, consistency_config={})
        out = t.translate_html(
            BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
            chapter_number=1,
        )
        self.assertIn('<span id="k1">', out)
        self.assertIn("VI:" + vi_of("第一章 你好"), out)
        self.assertIn("VI:" + vi_of("世界"), out)
        self.assertIn("<p>VI:" + vi_of("第三段") + "</p>", out)
        self.assertEqual(t.stats["segments_translated"], 5)
        self.assertEqual(set(engine.modes), {"segments"})

    def test_missing_id_is_requested_again_alone(self):
        engine = _SegmentEngine(drop_first_time=1)
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                chapter_number=1,
            )
        self.assertEqual(engine.calls, 2)
        # second request carries only the dropped id
        self.assertEqual(engine.payloads[1], [1])
        self.assertIn("VI:" + vi_of("第一章 你好"), out)
        self.assertEqual(t.stats["segment_map_errors"], 1)

    def test_a_timed_out_request_is_retried_instead_of_ending_the_job(self):
        """The real failure: "WebAI request timed out after 240s" is raised by the
        engine, escaped the segment loop and set the job to error at chapter 558
        of 912. The chunk pipeline has always retried transport errors; segment
        mode must too, otherwise one slow chapter throws away the whole book."""
        calls = {"n": 0}

        def answer(rows, call):
            calls["n"] = call
            if call == 1:
                raise RuntimeError("WebAI request timed out after 240s")
            return "\n".join(
                f"**{seg_id}** VI:{vi_of(seg_text)}" for seg_id, seg_text in rows
            )

        engine = _SegmentEngine(answer=answer)
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                chapter_number=558,
            )
        self.assertEqual(calls["n"], 2)                 # asked again, did not die
        self.assertEqual(t.stats["api_errors"], 1)
        self.assertIn("VI:" + vi_of("第三段"), out)

    def test_a_dead_endpoint_errors_instead_of_retrying_forever(self):
        """Retry-forever is for flaky proxies. A proxy that is simply gone must
        end the job with the engine's own message: "running" with a silent retry
        loop is indistinguishable from stuck, which is what this bug looked
        like to the user."""
        def answer(rows, call):
            raise RuntimeError("WebAI request failed: HTTP 502 - upstream")

        engine = _SegmentEngine(answer=answer)
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            with self.assertRaises(RuntimeError) as caught:
                t.translate_html(
                    BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                    chapter_number=3,
                )
        self.assertEqual(engine.calls, SEGMENT_TRANSPORT_MAX_ATTEMPTS)
        self.assertIn("Giving up after", str(caught.exception))

    def test_a_bounded_retry_budget_still_gives_up(self):
        """Retry forever is the default; a job that sets `max_tries` must still
        see the error instead of looping on a dead endpoint."""
        def answer(rows, call):
            raise RuntimeError("WebAI request failed: HTTP 502 - upstream")

        engine = _SegmentEngine(answer=answer)
        t = Translator(engine, consistency_config={})
        t.max_tries = 2
        with mock.patch("time.sleep"):
            with self.assertRaises(RuntimeError):
                t.translate_html(
                    BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                    chapter_number=2,
                )
        self.assertEqual(engine.calls, 2)

    def test_a_half_chinese_segment_is_rejected_and_retried(self):
        """Chapter 250 shape: the answer translates the first clause and leaves
        the rest in Chinese. That segment must never reach the book."""
        zh_left = "我们今天去公园散步吧顺便买点东西回来"

        def answer(rows, call):
            if call == 1:
                return "\n".join(
                    f"**{seg_id}** Hắn nhìn nàng nói hôm nay trời đẹp {zh_left}"
                    for seg_id, _text in rows
                )
            return "\n".join(
                f"**{seg_id}** Hắn nhìn nàng nói hôm nay thời tiết rất đẹp."
                for seg_id, _text in rows
            )

        engine = _SegmentEngine(answer=answer)
        t = Translator(engine, consistency_config={})
        html = "<html><body><p>他看着她说今天天气很好。</p></body></html>"
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(html, "html.parser"), chapter_number=250
            )
        self.assertNotIn("今天我们", out)                     # no Chinese in the book
        self.assertIn("Hắn nhìn nàng nói hôm nay thời tiết rất đẹp.", out)
        self.assertEqual(engine.calls, 2)                    # asked once more

    def test_only_the_chinese_segment_is_asked_again(self):
        """The 20% budget is per segment: two Vietnamese paragraphs of the same
        batch must not be re-sent because one line came back in Chinese."""
        zh_seg = "这个丫头还给我染发，你们都没有做到这一点。"

        def answer(rows, call):
            if call == 1:
                lines = []
                for seg_id, text in rows:
                    # Leave the short line untranslated; translate the rest.
                    lines.append(
                        f"**{seg_id}** {text}" if "染发" in text
                        else f"**{seg_id}** Con bé này còn nhuộm tóc cho tôi nữa."
                    )
                return "\n".join(lines)
            return "\n".join(
                f"**{seg_id}** Con bé này còn nhuộm tóc cho tôi, các người đều "
                "không làm được điều đó."
                for seg_id, _text in rows
            )

        engine = _SegmentEngine(answer=answer)
        t = Translator(engine, consistency_config={})
        html = (
            "<html><body>"
            "<p>Hơn thế nữa, vị lão giáo sư họ Quan khẽ đưa tay vuốt nhẹ lọn tóc mai.</p>"
            f"<p>{zh_seg}</p>"
            "<p>Đúng lúc mọi người đang bộc bạch tâm sự lưu luyến lúc chia tay.</p>"
            "</body></html>"
        )
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(html, "html.parser"), chapter_number=250
            )
        self.assertNotIn("染发", out)                 # the Chinese line was replaced
        self.assertIn("nhuộm tóc", out)
        self.assertEqual(engine.calls, 2)
        # the retry carried only the segment that came back Chinese
        self.assertEqual(len(engine.payloads[1]), 1)

    def test_a_segment_kept_in_chinese_within_the_budget_is_kept(self):
        """A couple of kept characters (a book title) must not loop forever."""
        engine = _SegmentEngine(
            answer=lambda rows, call: "\n".join(
                f"**{seg_id}** Tôi đang đọc 三体." for seg_id, _text in rows
            )
        )
        t = Translator(engine, consistency_config={})
        out = t.translate_html(
            # The source must be Chinese: the pasted-source gate compares the
            # source text with the output, so a Vietnamese fixture would (rightly)
            # look like a model that echoed its input.
            BeautifulSoup("<html><body><p>我正在读三体。</p></body></html>",
                          "html.parser"),
            chapter_number=1,
        )
        self.assertEqual(engine.calls, 1)
        self.assertIn("三体", out)

    def test_a_joined_answer_that_cuts_a_sentence_is_retried(self):
        """The ch232 failure end to end: the cut block must not be written."""

        def answer(rows, call):
            if call == 1:
                # Block 2's marker lands mid-line and block 1 is cut after its
                # first clause — the shape that produced
                # "…Đừng vội đã chứ**110** Trịnh Hạo …" in the book.
                return (
                    "**1** VI:Xin chào thế giới"
                    "**2** VI:Chúng ta là bạn bè của nhau đấy.\n"
                    "**3** VI:Tạm biệt nhé.\n"
                )
            return "\n".join(
                f"**{seg_id}** VI:{vi_of(seg_text)}" for seg_id, seg_text in rows
            )

        engine = _SegmentEngine(answer=answer)
        t = Translator(engine, consistency_config={})
        html = (
            "<html><body><p>你好世界朋友们。</p><p>我们是朋友。</p>"
            "<p>再见吧。</p></body></html>"
        )
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(html, "html.parser"), chapter_number=1
            )
        self.assertNotIn("**", out)
        first = out.split("<p>")[1]
        self.assertNotIn("Chúng ta là bạn bè", first)          # not glued
        self.assertTrue(first.startswith("VI:" + vi_of("你好世界朋友们。")))

    def test_stuck_segment_is_handed_to_the_chunk_pipeline(self):
        # id 3 never comes back -> after two rejections the chunk path takes it.
        engine = _SegmentEngine(refuse_ids={3})
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                chapter_number=1,
            )
        self.assertGreaterEqual(t.stats["segment_handoffs"], 1)
        self.assertTrue(t.engine.modes[0] == "segments")
        # the chunk pipeline ran with its own prompt mode at some point
        self.assertIn("html", engine.modes)
        self.assertIn(vi_of("第三段"), out)  # never lost

    def test_legacy_html_path_still_selectable(self):
        class RawEngine(TranslationEngine):
            def __init__(self):
                super().__init__(from_lang="zh", to_lang="vi")

            def translate(self, text):
                return text.replace("你好", "xin chào")

        t = Translator(RawEngine(), consistency_config={}, segment_mode=False)
        out = t.translate_html(
            BeautifulSoup("<html><body><p>你好</p></body></html>", "html.parser"),
            chapter_number=1,
        )
        self.assertIn("xin chào", out)


class TestTruncatedAnswer(unittest.TestCase):
    """A max_tokens cut keeps every number: only the ending betrays it."""

    def test_last_line_cut_mid_sentence_is_retried(self):
        html = (
            "<div><p>妈。</p>"
            "<p>下车前调戏了一下黄柏涵，陈着的心情很愉悦。</p></div>"
        )
        calls = {"n": 0}

        def answer(rows, call):
            calls["n"] = call
            lines = [f"**{i}** VI:{vi_of(t)}" for i, t in rows]
            if call == 1:
                lines[-1] = f"**{rows[-1][0]}** VI:anh ta noi xong roi"  # cut
            return "\n".join(lines)

        engine = _SegmentEngine(answer=answer)
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(f"<html><body>{html}</body></html>", "html.parser"),
                chapter_number=1,
            )
        self.assertEqual(calls["n"], 2)
        self.assertNotIn("anh ta noi xong roi", out)   # the cut version was dropped
        self.assertIn("VI:" + vi_of("下车前调戏了一下黄柏涵，陈着的心情很愉悦。"), out)

    def test_finished_sentence_is_not_retried(self):
        html = "<div><p>他说完之后就走了。</p></div>"
        engine = _SegmentEngine()
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            t.translate_html(
                BeautifulSoup(f"<html><body>{html}</body></html>", "html.parser"),
                chapter_number=1,
            )
        self.assertEqual(engine.calls, 1)

    def test_guard_thresholds(self):
        from pytb.translator import _looks_truncated

        self.assertTrue(_looks_truncated("他说完之后就走了。", "Anh ấy nói xong"))
        self.assertFalse(_looks_truncated("他说完之后就走了。", "Anh ấy nói xong."))
        self.assertFalse(_looks_truncated("未完成", "anh ta"))     # too short
        self.assertFalse(_looks_truncated("未完", "anh ta"))


class TestBoundedRetry(unittest.TestCase):
    """An answer that keeps losing ids must never retry forever.

    Segment mode has three bounded stages: per-id retry (2 rejections), group
    halving (2 consecutive empty answers), then a handoff to the chunk pipeline,
    which owns its own attempts cap.  These tests pin the call budget down.
    """

    HTML = "<div><p>第一段</p><p>第二段</p><p>第三段</p></div>"

    def _run(self, engine):
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                chapter_number=1,
            )
        return t, out

    def test_answers_without_numbers_terminate(self):
        # Model translates but never numbers the lines: unparsable every time.
        engine = _SegmentEngine(answer=lambda rows, call: "bản dịch không số")
        t, out = self._run(engine)
        self.assertGreaterEqual(t.stats["segment_map_errors"], 1)
        # every segment ends up with text (handoff), nothing is lost
        self.assertIn("第一段", out)
        # 3 segment-stage attempts per segment + up to
        # SHORT_UNTRANSLATED_MAX_ATTEMPTS chunk attempts per handed-off segment.
        self.assertLessEqual(engine.calls, 6 * t.stats["segments_total"] + 4)

    def test_numbering_only_some_ids_terminates(self):
        # Only id 1 is ever returned: the other ids must be handed off, not
        # re-requested in an endless loop.
        engine = _SegmentEngine(
            answer=lambda rows, call: "\n".join(
                f"**{seg_id}** VI:{vi_of(seg_text)}" for seg_id, seg_text in rows if seg_id == 1
            )
        )
        t, out = self._run(engine)
        self.assertGreaterEqual(t.stats["segment_handoffs"], 1)
        self.assertIn("VI:" + vi_of("第一段"), out)
        self.assertLessEqual(engine.calls, 40)

    def test_repeated_ids_terminate(self):
        # Model repeats the first number for every line (ids are "lost").
        engine = _SegmentEngine(answer=lambda rows, call: "**1** VI:sai")
        t, out = self._run(engine)
        self.assertGreaterEqual(t.stats["segment_map_errors"], 1)
        self.assertLessEqual(engine.calls, 40)
        self.assertIn("第二段", out)          # unfixable text stays as the source

    def test_huge_batch_of_missing_ids_still_covers_everything(self):
        # 40 segments, answers always one short: the count check must keep
        # asking, see progress, and finish with every segment translated.
        html = "<div>" + "".join(f"<p>câu {i}</p>" for i in range(1, 41)) + "</div>"
        engine = _SegmentEngine(
            answer=lambda rows, call: "\n".join(
                f"**{seg_id}** VI:{vi_of(seg_text)}"
                for seg_id, seg_text in rows
                if seg_id != rows[0][0]
            )
        )
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(f"<html><body>{html}</body></html>", "html.parser"),
                chapter_number=1,
            )
        self.assertLessEqual(engine.calls, 120)
        # 39 came back with numbers, the stubborn one was handed to the chunk
        # pipeline: nothing is lost and the loop still terminated.
        self.assertEqual(out.count("VI:câu"), 39)
        self.assertEqual(out.count("VI_PLAIN:câu"), 1)
        self.assertEqual(t.stats["segments_translated"], 40)
        self.assertEqual(t.stats["segment_handoffs"], 1)


class TestSegmentGuards(unittest.TestCase):
    """Pinyin and Hán-Việt calque stay rejected in segment mode too."""

    CALQUE = (
        "Từ hoả xa trạm xuất lai hậu, Trần Hữu Hợi tựu trực tiếp tọa xa, "
        "đích thân ngã cầm liễu hành lý dã bất hồi đầu trứ."
    )

    def _translator(self, engine):
        import tempfile

        tmp = tempfile.mkdtemp()
        return Translator(
            engine,
            consistency_config={},
            global_rules_path=os.path.join(tmp, "r.rules.json"),
        )

    def test_pinyin_segment_is_rejected_and_retried(self):
        def answer(rows, call):
            name = "Chen Zhao" if call == 1 else "Trần Trứ"
            return "\n".join(f"**{seg_id}** {name} đi tới" for seg_id, _ in rows)

        engine = _SegmentEngine(answer=answer)
        t = self._translator(engine)
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(
                    "<html><body><p>陈着 走了过来</p></body></html>", "html.parser"
                ),
                chapter_number=1,
            )
        self.assertEqual(engine.calls, 2)
        self.assertIn("Trần Trứ", out)

    def test_calque_segment_is_rejected(self):
        t = self._translator(_JsonEngine())
        issue, names, hits = t._segment_issues("他从火车站出来后", self.CALQUE)
        self.assertEqual(issue, "calque")
        self.assertTrue(hits)

    def test_good_segment_passes_both_guards(self):
        t = self._translator(_JsonEngine())
        issue, _, _ = t._segment_issues(
            "他从火车站出来后", "Sau khi ra khỏi nhà ga, anh ấy đi thẳng."
        )
        self.assertIsNone(issue)

    def test_echoed_segment_is_rejected(self):
        t = self._translator(_JsonEngine())
        src = "他顾天明和苏慕容破天荒地提早回了家看着满桌子的菜什么山珍海味应有尽有"
        issue, _, _ = t._segment_issues(src, src)
        self.assertEqual(issue, "untranslated")


class TestEnginePromptModes(unittest.TestCase):
    def test_prompt_switches_with_mode(self):
        class Engine(TranslationEngine):
            def translate(self, text):
                return text

        engine = Engine("zh", "vi")
        self.assertIn("Tag safety protocol", engine.system_prompt())
        engine.set_prompt_mode("segments")
        prompt = engine.system_prompt()
        self.assertIn("**1**", prompt)
        self.assertIn("SEGMENT CONTRACT", prompt)
        self.assertNotIn("Tag safety protocol", prompt)
        engine.set_prompt_mode("html")
        self.assertIn("Tag safety protocol", engine.system_prompt())

    def test_segment_context_wrapper_uses_current_segments(self):
        class Engine(TranslationEngine):
            def translate(self, text):
                return text

        engine = Engine("zh", "vi")
        engine.set_prompt_mode("segments")
        wrapped = engine.build_contextual_input(
            "**1** 你好", chapter_rules="rules", previous_translated=["a"]
        )
        self.assertIn("<CURRENT_SEGMENTS>", wrapped)
        self.assertIn("<CHAPTER_RULES>", wrapped)
        self.assertNotIn("<CURRENT_CHUNK>", wrapped)


if __name__ == "__main__":
    unittest.main(verbosity=2)
