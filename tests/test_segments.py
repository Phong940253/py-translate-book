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
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bs4 import BeautifulSoup

from translator.engines.base import TranslationEngine
from translator.segmenter import (
    Segment,
    SegmentMapError,
    build_payload,
    build_requests,
    is_translatable,
    parse_segment_output,
    segment_html,
)
from translator.translator import Translator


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


class _JsonEngine(TranslationEngine):
    """Answers segment requests in the requested JSON shape."""

    def __init__(self, marker="VI", drop_first_time=None, refuse_ids=()):
        super().__init__(from_lang="zh", to_lang="vi")
        self.marker = marker
        self.drop_first_time = drop_first_time
        self.refuse_ids = set(refuse_ids)
        self.calls = 0
        self.payloads = []
        self.modes = []

    def translate(self, text):
        self.calls += 1
        self.modes.append(self.prompt_mode)
        start = text.rfind('{"segments"')
        if start == -1:
            # Plain-text handoff from the chunk pipeline.
            return f"{self.marker}_PLAIN:{text.strip()}"
        payload = json.loads(text[start:].split("\n\nInput:")[0].strip())
        self.payloads.append([seg["id"] for seg in payload["segments"]])
        dropped = self.drop_first_time if self.calls == 1 else None
        entries = []
        for seg in payload["segments"]:
            if seg["id"] in self.refuse_ids:
                continue
            entries.append({"id": seg["id"], "text": f"{self.marker}:{seg['text']}"})
        if dropped is not None and entries:
            entries = [entry for entry in entries if entry["id"] != dropped]
        return json.dumps({"segments": entries}, ensure_ascii=False)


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
        self.assertIn("VI:第一章 你好", out)
        self.assertIn("VI:世界", out)
        self.assertIn('<p>VI:第三段</p>', out)
        self.assertEqual(t.stats["segments_translated"], 5)
        self.assertEqual(set(engine.modes), {"segments"})

    def test_missing_id_is_requested_again_alone(self):
        engine = _JsonEngine(drop_first_time=1)
        t = Translator(engine, consistency_config={})
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(f"<html><body>{self.HTML}</body></html>", "html.parser"),
                chapter_number=1,
            )
        self.assertEqual(engine.calls, 2)
        # second request carries only the dropped id
        self.assertEqual(engine.payloads[1], [1])
        self.assertIn("VI:第一章 你好", out)
        self.assertEqual(t.stats["segment_map_errors"], 1)

    def test_stuck_segment_is_handed_to_the_chunk_pipeline(self):
        # id 3 never comes back -> after two rejections the chunk path takes it.
        engine = _JsonEngine(refuse_ids={3})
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
        self.assertIn("第三段", out)  # never lost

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
        class Engine(_JsonEngine):
            def translate(self, text):
                self.calls += 1
                self.payloads.append(None)
                start = text.rfind('{"segments"')
                payload = json.loads(text[start:].split("\n\nInput:")[0].strip())
                if self.calls == 1:
                    return json.dumps(
                        {"segments": [
                            {"id": seg["id"], "text": "Bai Qing Xia đi tới"}
                            for seg in payload["segments"]
                        ]},
                        ensure_ascii=False,
                    )
                return json.dumps(
                    {"segments": [
                        {"id": seg["id"], "text": "Bạch Thanh Hạ đi tới"}
                        for seg in payload["segments"]
                    ]},
                    ensure_ascii=False,
                )

        engine = Engine()
        engine.payloads = []
        t = self._translator(engine)
        with mock.patch("time.sleep"):
            out = t.translate_html(
                BeautifulSoup(
                    "<html><body><p>白清夏 走了过来</p></body></html>", "html.parser"
                ),
                chapter_number=1,
            )
        self.assertEqual(engine.calls, 2)
        self.assertIn("Bạch Thanh Hạ", out)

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
        self.assertIn('{"segments"', prompt)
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
            '{"segments": []}', chapter_rules="rules", previous_translated=["a"]
        )
        self.assertIn("<CURRENT_SEGMENTS>", wrapped)
        self.assertIn("<CHAPTER_RULES>", wrapped)
        self.assertNotIn("<CURRENT_CHUNK>", wrapped)


if __name__ == "__main__":
    unittest.main(verbosity=2)
