"""Offline unit tests for pytb.translator (no AI calls).

Covers:
  TC-1   : retries are unlimited by default (max_tries=0 → never give up);
           an explicit positive max_tries still bounds structural failures.
  TC-2..5: wrapper/heading repairs keep the chunk's tag balance intact
           (the tag-equality accept/reject guard was removed).
  TC-9   : _split_oversized_chunk never splits an HTML tag in half.
  TC-10..: _has_untranslated_content rejects model echoes (verbatim or with
           trivial edits) while tolerating proper-noun residue and
           number-only chunks; untranslated failures retry past max_tries
           (stoppable via should_stop) with periodic manual-queue records.
"""
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bs4 import BeautifulSoup
from pytb.translator import (
    Translator,
    DEFAULT_MAX_TRIES,
    _repair_wrapper_balance,
    _tag_balance,
    _TranslationStopped,
)
from pytb.engines.base import TranslationEngine
from pytb.translate.common import SHORT_UNTRANSLATED_MAX_ATTEMPTS


class FakeEngine(TranslationEngine):
    """Duck-typed stub engine; never calls a real API."""

    def __init__(self, behave="empty"):
        super().__init__(from_lang="EN", to_lang="VI")
        self.calls = 0
        self.behave = behave

    def supports_batch(self):
        return False

    def translate(self, text):
        self.calls += 1
        if self.behave == "empty":
            return ""
        if self.behave == "nodiv":
            # drop <div> but keep <span>
            return text.replace("<div>", "").replace("</div>", "")
        if self.behave == "good":
            # keep structure, only translate text nodes crudely
            import re
            return re.sub(r"(?<=>)[^<>]+(?=<)", lambda m: "DICH_" + m.group(0)[:6], text)
        return text


class TestRetryCap(unittest.TestCase):
    def test_default_is_unlimited(self):
        # 0 = unlimited: a chunk is retried until it translates or the job is
        # stopped — the source text is never written just to make progress.
        self.assertEqual(DEFAULT_MAX_TRIES, 0)

    def test_retry_bounded(self):
        soup = BeautifulSoup(
            "<html><body><p>Hello world test chunk here</p></body></html>",
            "html.parser",
        )
        # segment_mode=False: this exercises the legacy raw-HTML chunk path.
        t = Translator(
            FakeEngine("empty"),
            max_tries=3,
            consistency_config={},
            segment_mode=False,
        )
        out = t.translate_html(soup, chapter_number=1)
        self.assertEqual(t.engine.calls, 3)
        # giving up keeps the original text
        self.assertIn("Hello world test chunk here", out)

    def test_zero_max_tries_means_unlimited(self):
        t = Translator(
            FakeEngine("good"),
            max_tries=0,
            consistency_config={},
        )
        self.assertEqual(t.max_tries, DEFAULT_MAX_TRIES)  # 0 = no cap
        self.assertFalse(t.max_tries)

    def test_default_never_falls_back_to_source_text(self):
        # Unlimited by default: an always-broken output must not cause the
        # original (Chinese) chunk to be written — the only way out is an
        # explicit stop of the job.
        t = Translator(
            FakeEngine("empty"),
            consistency_config={},
        )
        with mock.patch("time.sleep"):
            with self.assertRaises(_TranslationStopped):
                t.translate_html(
                    BeautifulSoup(
                        "<html><body><p>Hello world test chunk here</p></body></html>",
                        "html.parser",
                    ),
                    chapter_number=1,
                    should_stop=lambda: t.engine.calls >= 5,
                )
        self.assertEqual(t.engine.calls, 5)
        self.assertEqual(t.stats["failed_chunks"], 0)


SRC = (
    '<div><p><span class="x">Hello world this is a test</span></p>'
    '<p><span class="x">Second paragraph here</span></p></div>'
)


class TestWrapperRepair(unittest.TestCase):
    """Cach B: model may append/complete outer wrapper tags (</section></div>);
    these must be repaired (not treated as a structural break) so chunks
    reassemble into valid HTML, while genuine content loss is still rejected.
    """

    def setUp(self):
        self.t = Translator(FakeEngine(), consistency_config={})

    def test_repair_strips_surplus_wrapper_closes(self):
        # Source chunk opens <div><section> but has NO closing wrapper inside it.
        src = ('<div class="galley-rw"><section class="body-rw Chapter-rw" id="c5">'
               '<p><span class="koboSpan" id="k1">Hello world</span></p>')
        # Model "completes" the document by appending closing wrappers.
        out = ('<div class="galley-rw"><section class="body-rw Chapter-rw" id="c5">'
               '<p><span class="koboSpan" id="k1">Xin chào thế giới</span></p>'
               '</section></div>')
        repaired = _repair_wrapper_balance(src, out)
        self.assertNotIn("</section>", repaired)
        self.assertNotIn("</div>", repaired)
        # After repair the tag balance matches the source again.
        self.assertEqual(_tag_balance(src), _tag_balance(repaired))

    def test_repair_handles_uppercase_wrapper_close(self):
        src = '<div class="galley-rw"><section id="c5"><p><span>x</span></p>'
        out = ('<div class="galley-rw"><section id="c5"><p><span>y</span></p>'
               '</SECTION></div> ')
        repaired = _repair_wrapper_balance(src, out)
        self.assertNotIn("</section>", repaired.lower())
        self.assertEqual(_tag_balance(src), _tag_balance(repaired))

    def test_repair_strips_surplus_wrapper_opens(self):
        src = '<p><span>x</span></p>'
        out = '<div><section><p><span>y</span></p>'
        repaired = _repair_wrapper_balance(src, out)
        self.assertNotIn("<div>", repaired)
        self.assertNotIn("<section>", repaired)

    # --- surplus heading wrappers (the chapter-146 re-wrap)

    def test_repair_strips_duplicate_heading_wrapper(self):
        # webai re-wraps the kept 第N章 heading in its own <h2> pair — nested,
        # or only re-opened. Retries are unlimited, so the guard spun forever
        # on chapter 146; the repair must leave the source's single heading.
        src = '<h2>第146章 【江别，我喜欢你，很喜欢你。】</h2><p>甲。</p>'
        for out in (
            '<h2><h2>Chương 146 【Giang Biệt】</h2></h2><p>Một.</p>',
            '<h2><h2>Chương 146 【Giang Biệt】</h2><p>Một.</p>',
        ):
            repaired = _repair_wrapper_balance(src, out)
            self.assertEqual(
                repaired, '<h2>Chương 146 【Giang Biệt】</h2><p>Một.</p>'
            )
            self.assertEqual(_tag_balance(src), _tag_balance(repaired))

    # --- surplus closes on tags the structural guard ignores (chapter 5 case)

    def test_repair_strips_surplus_paragraph_close(self):
        # Real chapter-5 output: one extra trailing </p>. <p> is excluded from
        # the structural guard, so without this repair it ships straight into
        # the epub as ill-formed XHTML and the chapter stops rendering.
        src = '<h2>第5章 脱了给我康康</h2><p>甲。</p><p>乙。</p>'
        out = '<h2>Chương 5</h2><p>Một.</p><p>Hai.</p></p>'
        repaired = _repair_wrapper_balance(src, out)
        self.assertEqual(repaired, '<h2>Chương 5</h2><p>Một.</p><p>Hai.</p>')
        self.assertEqual(_tag_balance(src), _tag_balance(repaired))

    def test_repair_keeps_legitimate_extra_paragraph_pair(self):
        # Splitting one source paragraph into two changes the counts but stays
        # balanced — that is a legal rewrite, not a surplus close.
        src = '<p>a</p><p>b</p>'
        out = '<p>a</p><p>b1</p><p>b2</p>'
        self.assertEqual(_repair_wrapper_balance(src, out), out)

    def test_repair_keeps_close_inherited_from_previous_chunk(self):
        # This chunk opens nothing and inherits its </p> from the chunk before
        # it: the source's own count (here: one close) is the target.
        src = 'tiếp tục</p>'
        out = 'tiếp tục</p>'
        self.assertEqual(_repair_wrapper_balance(src, out), out)
        # ...and an extra one beyond the source's is still stripped.
        out2 = 'tiếp tục</p></p>'
        self.assertEqual(_repair_wrapper_balance(src, out2), 'tiếp tục</p>')

    def test_repair_does_not_confuse_p_with_lookalike_tags(self):
        # </pre> starts with "</p" — the match must be exact.
        src = '<p>a</p>'
        out = '<p>a</p><pre>q</pre></p>'
        self.assertEqual(
            _repair_wrapper_balance(src, out), '<p>a</p><pre>q</pre>'
        )

    def test_translate_chunk_repairs_surplus_paragraph_close(self):
        # End-to-end: the extra </p> must neither trigger a retry nor reach
        # the returned translation.
        src = '<p>Hello world test chunk</p><p>Second paragraph</p>'

        class SurplusPCloseEngine(FakeEngine):
            def translate(self, text):
                self.calls += 1
                return (text.replace("Hello world test chunk", "Xin chào thế giới")
                            .replace("Second paragraph", "Đoạn thứ hai") + "</p>")

        t = Translator(SurplusPCloseEngine(), consistency_config={})
        out = t._translate_chunk(src, chapter_number=5)
        self.assertEqual(t.engine.calls, 1)  # no retry
        self.assertTrue(out.endswith("</p>"))
        self.assertFalse(out.endswith("</p></p>"))

    def test_translate_chunk_repairs_duplicate_heading(self):
        # End-to-end: the re-wrapped heading must neither trigger a retry nor
        # reach the returned translation (chapter-146 loop).
        src = '<h2>第146章 【江别】</h2><p>第一段文字</p>'

        class ReWrapHeadingEngine(FakeEngine):
            def translate(self, text):
                self.calls += 1
                return ('<h2><h2>Chương 146 【Giang Biệt】</h2></h2>'
                        '<p>Đoạn một văn bản.</p>')

        t = Translator(ReWrapHeadingEngine(), consistency_config={})
        out = t._translate_chunk(src, chapter_number=146)
        self.assertEqual(t.engine.calls, 1)  # no retry
        self.assertNotIn("<h2><h2>", out)
        self.assertIn("Chương 146 【Giang Biệt】</h2><p>Đoạn một văn bản.</p>", out)


    def test_translate_chunk_accepts_surplus_wrapper_close(self):
        # End-to-end through _translate_chunk: a surplus wrapper close must NOT
        # cause a retry, and must be stripped from the returned translation.
        src = ('<div class="galley-rw"><section id="c5">'
               '<p><span class="k">Hello world test chunk</span></p>')

        class SurplusCloseEngine(FakeEngine):
            def translate(self, text):
                self.calls += 1
                return (text.replace("Hello world test chunk", "Xin chào thế giới đoạn kiểm tra")
                            + "</section></div>")

        t = Translator(SurplusCloseEngine(), consistency_config={})
        out = t._translate_chunk(src, chapter_number=5)
        self.assertEqual(t.engine.calls, 1)  # no retry
        self.assertNotIn("</section>", out)
        self.assertNotIn("</div>", out)
        self.assertIn("Xin chào thế giới đoạn kiểm tra", out)

    def test_translate_chunk_stops_on_should_stop(self):
        # A chunk that would retry (output echoes the source) must abort via
        # _TranslationStopped instead of looping, when should_stop fires.
        class BadEngine(FakeEngine):
            def translate(self, text):
                self.calls += 1
                # only the first paragraph -> completeness mismatch -> retry
                return text.split("</p>")[0] + "</p>"

        state = {"n": 0}

        def should_stop():
            state["n"] += 1
            return state["n"] >= 2  # allow first attempt, then stop

        t = Translator(BadEngine(), consistency_config={})
        with self.assertRaises(_TranslationStopped):
            t._translate_chunk(SRC, should_stop=should_stop)
        # Only the first attempt ran: no backoff sleep, no second attempt.
        self.assertEqual(t.engine.calls, 1)


class TestOversizeSplit(unittest.TestCase):
    def test_does_not_split_inside_tag(self):
        t = Translator(FakeEngine(), fallback_max_chunk_size=80,
                       consistency_config={})
        # one long run of a single opening tag + text, no boundary tokens
        text = "<p><span>" + ("x" * 400) + "</span></p>"
        parts = t._split_oversized_chunk(text, max_size=80)
        joined = "".join(parts)
        self.assertEqual(joined, text)
        # no chunk ends with a partial tag like "<sp"
        for p in parts:
            self.assertNotRegex(p, r"<[a-zA-Z]*$")

    def test_splits_at_paragraph_end_not_after_next_opener(self):
        # Regression: after an echo split, a chunk used to be cut right after
        # the next "<p>", so the following part began with naked text. Models
        # drop such fragments and <p> is not a structural guard (chapter 315).
        t = Translator(FakeEngine(), fallback_max_chunk_size=200,
                       consistency_config={})
        text = "".join(f"<p>第{i}段" + "文" * 88 + "</p>" for i in range(12))
        parts = t._split_oversized_chunk(text, max_size=200)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(parts), text)
        for p in parts:
            self.assertTrue(p.startswith("<p>"), p[:24])
            self.assertTrue(p.endswith("</p>"), p[-24:])
            self.assertNotIn("<p><p>", p)


class FakeBatchEngine(TranslationEngine):
    """Stub engine with batch support (never calls a real API)."""

    def __init__(self):
        super().__init__(from_lang="EN", to_lang="VI")
        self.batch_calls = 0

    def supports_batch(self):
        return True

    def _translate_text(self, text):
        # Faithful "translation": prefix visible text nodes, preserve all tags.
        return re.sub(r"(?<=>)[^<>]+(?=<)", lambda m: "DICH_" + m.group(0), text)

    def translate(self, text):
        return self._translate_text(text)

    def translate_batch(self, texts):
        self.batch_calls += 1
        return [self._translate_text(t) for t in texts]


class TestBatchPath(unittest.TestCase):
    """Provider batch API: legacy raw-HTML chunks (segment_mode=False)."""

    def _soup(self, body):
        return BeautifulSoup(f"<html><body>{body}</body></html>", "html.parser")

    def test_batch_translates_with_p_split(self):
        t = Translator(FakeBatchEngine(), consistency_config={}, segment_mode=False)
        soup = self._soup("<p>Alpha one two</p><p>Beta three four</p>")
        out = t.translate_book_html_batch([soup], chapter_numbers=[1])
        self.assertEqual(len(out), 1)
        self.assertIn("DICH_", out[0])
        self.assertIn("</p>", out[0])

    def test_batch_dedup_and_p_br_split(self):
        t = Translator(FakeBatchEngine(), consistency_config={}, segment_mode=False)
        # one chapter uses <p>, another uses <br> -> per-chapter re-eval
        soup_p = self._soup("<p>Alpha</p><p>Beta</p>")
        soup_br = self._soup("<p>X<br>Y<br>Z</p>")
        out = t.translate_book_html_batch([soup_p, soup_br])
        self.assertEqual(len(out), 2)
        self.assertIn("</p>", out[0])
        self.assertIn("<br>", out[1])
        # engine.batch_calls == 1 (both chapters queued together)
        self.assertEqual(t.engine.batch_calls, 1)

    def test_batch_consistency_context_does_not_crash(self):
        t = Translator(
            FakeBatchEngine(), consistency_config={"enabled": True}, segment_mode=False
        )
        soup = self._soup("<p>One two three</p><p>Four five six</p>")
        out = t.translate_book_html_batch([soup], chapter_numbers=[1])
        self.assertEqual(len(out), 1)
        self.assertIn("DICH_", out[0])


class _TimedFakeEngine(FakeEngine):
    """FakeEngine that actually waits a moment so API timing is measurable."""

    def translate(self, text):
        import time as _t

        _t.sleep(0.001)
        return super().translate(text)


class TestMonitoring(unittest.TestCase):
    def test_stats_track_api_time_and_current_chunk(self):
        soup = BeautifulSoup(
            "<html><body><p>Hello world this is a test</p>"
            "<p>Second paragraph here friend</p></body></html>",
            "html.parser",
        )
        eng = _TimedFakeEngine("good")
        t = Translator(
            eng,
            consistency_config={},
            segment_mode=False,
        )
        out = t.translate_html(soup, chapter_number=3)
        self.assertIn("DICH_", out)

        stats = t.get_stats()
        # API timing
        self.assertEqual(stats["api_calls"], eng.calls)
        self.assertGreater(stats["api_calls"], 0)
        self.assertGreater(stats["api_time_total_ms"], 0)
        self.assertGreaterEqual(stats["api_time_avg_ms"], 0)
        # current chunk diff snapshot (last chunk processed)
        cc = stats["current_chunk"]
        self.assertIsNotNone(cc)
        self.assertEqual(cc["chapter"], 3)
        # index must equal total: current_chunk always reflects the final chunk
        self.assertEqual(cc["index"], cc["total"])
        self.assertGreaterEqual(cc["index"], 1)
        self.assertTrue(cc["source"])
        self.assertIn("DICH_", cc["translated"])


class TestUntranslatedGuard(unittest.TestCase):
    """Model echoes (verbatim or with trivial edits) must be rejected and
    retried; tolerated residue (proper nouns) and number-only chunks must not
    false-positive."""

    ZH_SRC = (
        "<p>顾天明和苏慕容破天荒地提早回了家看着满桌子的菜什么山珍海味"
        "鲍鱼龙虾应有尽有顾言嘴角一抽地向自己爸妈问道今天是什么日子</p>"
    )

    def setUp(self):
        self.t = Translator(FakeEngine(), consistency_config={})

    def test_verbatim_echo_rejected(self):
        self.assertTrue(self.t._has_untranslated_content(self.ZH_SRC, self.ZH_SRC))

    def test_trivial_edit_echo_rejected(self):
        # The reported case: echo with a couple of words changed.
        out = self.ZH_SRC.replace("顾言嘴角一抽", "顾言笑了笑").replace(
            "今天是什么日子", "今天是什么好日子啊")
        self.assertTrue(self.t._has_untranslated_content(self.ZH_SRC, out))

    def test_faithful_translation_accepted(self):
        out = ("<p>Cố Thiên Minh và Tô Mộ Dung hiếm hoi về nhà sớm, nhìn mâm cơm "
               "đầy sơn hào hải vị, Cố Ngôn giật khóe miệng hỏi cha mẹ hôm nay là ngày gì</p>")
        self.assertFalse(self.t._has_untranslated_content(self.ZH_SRC, out))

    def test_small_proper_noun_residue_tolerated(self):
        src = "<p>Chào buổi sáng mọi người hôm nay chúng ta họp ở đây nhé bạn</p>"
        out = "<p>Chào buổi sáng 顾言 hôm nay chúng ta họp ở đây nhé bạn</p>"
        self.assertFalse(self.t._has_untranslated_content(src, out))

    def test_half_translated_paragraph_rejected(self):
        """Chapter 250 shape: the first half is Vietnamese, the rest is still
        Chinese. The residue is small next to a long source, so the old
        source-relative budget let it through — measure the output instead."""
        src = "<p>他看着她说今天天气很好我们一起去公园散步吧顺便买点东西回来</p>"
        out = ("<p>Hắn nhìn nàng nói hôm nay thời tiết rất đẹp我们一起去公园散步吧"
               "顺便买点东西回来</p>")
        self.assertTrue(self.t._has_untranslated_content(src, out))

    def test_chinese_share_just_over_the_budget_is_rejected(self):
        # 10 Chinese chars in 46 visible = 22% > 20%.
        out = "Câu này đã dịch 我们今天去公园散步吧 nốt phần còn lại của đoạn văn."
        self.assertTrue(self.t._has_untranslated_content("<p>我们去公园散步</p>", out))

    def test_chinese_share_under_the_budget_is_accepted(self):
        # 9 Chinese chars in 80 visible = 11% < 20%.
        out = ("Câu này đã được dịch đầy đủ 我们今天去公园散步 nốt phần còn lại "
               "của đoạn văn dài, không còn gì phải sửa nữa cả.")
        self.assertFalse(self.t._has_untranslated_content("<p>我们去公园散步</p>", out))

    def test_a_kept_book_title_is_not_a_leak(self):
        """Under the absolute floor: a few kept characters must not loop."""
        out = "<p>Tôi đang đọc 三体 và thấy nó rất hay.</p>"
        self.assertFalse(self.t._has_untranslated_content("<p>我在看三体</p>", out))

    def test_cjk_ratio_is_configurable(self):
        t = Translator(FakeEngine(), consistency_config={}, max_cjk_ratio=0.5)
        out = "Câu này đã dịch 我们今天去公园散步吧 nốt phần còn lại của đoạn văn."
        self.assertFalse(t._has_untranslated_content("<p>我们去公园散步</p>", out))

    def test_a_short_line_left_in_chinese_is_rejected(self):
        """「好。」 / 「唔—」 are 1-3 chars: both budgets used to skip them, so a
        reader met raw Chinese lines in an otherwise Vietnamese chapter."""
        self.assertTrue(self.t._has_untranslated_content("「好。」", "「好。」"))
        self.assertTrue(self.t._has_untranslated_content("「唔—」", "「唔—」"))
        self.assertTrue(
            self.t._has_untranslated_content("「唔————这个——」", "「唔————这个——」")
        )

    def test_a_chinese_line_inside_quotes_is_rejected(self):
        """A quoted utterance is always translatable: "「哦，谢谢。」Lý Lạc nhìn…"
        is 3 Han chars, under every budget, and still raw Chinese to the reader."""
        src = "<p>「哦，谢谢。」李珞看着他俩的小动作，感觉鸡皮疙瘩都起来了。</p>"
        out = "<p>「哦，谢谢。」Lý Lạc nhìn mấy chiêu trò của hai cô bé, cảm giác nổi hết cả da gà.</p>"
        self.assertTrue(self.t._has_untranslated_content(src, out))
        self.assertFalse(
            self.t._has_untranslated_content(src, "<p>「Ồ, cảm ơn.」Lý Lạc nhìn hai cô bé.</p>")
        )

    def test_a_pasted_source_line_with_an_arrow_is_rejected(self):
        """Chat-log chapters came back as "【任筝】：咋回事儿啊？ -> 【Nhậm Tranh】: …":
        the source part is only 5 Han chars, so the 8-char copy rule missed it."""
        src = "<p>【任筝】：咋回事儿啊？@谢树臣</p>"
        out = "<p>【任筝】：咋回事儿啊？@谢树臣 -> 【Nhậm Tranh】: Chuyện gì thế nhỉ? @Tạ Thụ Thần</p>"
        self.assertTrue(self.t._has_untranslated_content(src, out))
        self.assertFalse(
            self.t._has_untranslated_content(src, "<p>【Nhậm Tranh】: Chuyện gì thế nhỉ? @Tạ Thụ Thần</p>")
        )

    def test_a_bracketed_title_in_chinese_is_still_tolerated(self):
        # 《...》 marks a title, not speech: the tolerated residue rules apply.
        out = "<p>Cậu ấy đang đọc 《三体》 và thấy nó rất hay, đọc một mạch hết luôn.</p>"
        self.assertFalse(self.t._has_untranslated_content("<p>他在看《三体》这本书</p>", out))

    def test_a_short_line_with_any_latin_letter_is_not_a_stub_leak(self):
        # The rule is "Chinese and no Latin letter at all": a line that came
        # back translated stays accepted whatever its length.
        self.assertFalse(self.t._has_untranslated_content("「好。」", "「Ừ.」"))
        self.assertFalse(self.t._has_untranslated_content("「3000米。」", "「3000 mét.」"))

    def test_source_pasted_next_to_its_translation_is_rejected(self):
        """The model answered "原文 -> bản dịch" (87 paragraphs in one book)."""
        src = "<p>「哎呀可不是嘛，附一中确实是稳了。」</p>"
        out = "<p>「哎呀可不是嘛，附一中确实是稳了。」 -> \"Ôi dào, đúng thế còn gì nữa.\"</p>"
        self.assertTrue(self.t._has_untranslated_content(src, out))

    def test_a_short_kept_title_inside_a_sentence_is_not_the_paste_rule(self):
        # 6 chars < the 8-char run: a kept title is still tolerated.
        out = "<p>Tôi đang đọc 《带走》 và thấy nó rất hay, đọc một mạch hết luôn.</p>"
        self.assertFalse(self.t._has_untranslated_content("<p>我在看《带走》这本书</p>", out))

    def test_a_chinese_target_language_is_not_checked_for_han(self):
        engine = FakeEngine()
        engine.to_lang = "Chinese"
        t = Translator(engine, consistency_config={})
        self.assertFalse(t._has_untranslated_content("「好。」", "「好。」"))

    def test_numbers_only_echo_accepted(self):
        src = "<p>123 !!! 456</p>"
        self.assertFalse(self.t._has_untranslated_content(src, src))

    def test_english_echo_rejected_language_agnostic(self):
        src = ("<p>Hello world, this is a long test sentence for echo detection, "
               "yes indeed my friend</p>")
        self.assertTrue(self.t._has_untranslated_content(src, src))
        out = ("<p>Xin chào thế giới, đây là câu kiểm tra dài để phát hiện echo, "
               "đúng vậy bạn tôi</p>")
        self.assertFalse(self.t._has_untranslated_content(src, out))

    def test_retry_prompt_mentions_rejection_and_target_lang(self):
        prompt = Translator._build_retry_input("chunk", reason="untranslated", to_lang="VI")
        self.assertIn("REJECTED", prompt)
        self.assertIn("VI", prompt)
        self.assertIn("chunk", prompt)
        # default reason keeps the legacy structure-focused prefix
        legacy = Translator._build_retry_input("chunk")
        self.assertNotIn("REJECTED", legacy)
        self.assertIn("chunk", legacy)


class EchoThenGoodEngine(TranslationEngine):
    """Echoes the input chunk unchanged for the first `echo_times` calls, then
    returns a CJK-free Vietnamese replacement preserving tags."""

    def __init__(self, echo_times=1):
        super().__init__(from_lang="ZH", to_lang="VI")
        self.calls = 0
        self.echo_times = echo_times
        self.last_inputs = []

    def supports_batch(self):
        return False

    def translate(self, text):
        self.calls += 1
        self.last_inputs.append(text)
        chunk = text.split("Input:\n", 1)[1] if "Input:\n" in text else text
        if self.calls <= self.echo_times:
            return chunk
        return re.sub(r"(?<=>)[^<>]+(?=<)", "Bản dịch tiếng Việt ở đây", chunk)


class TestUntranslatedRetryLoop(unittest.TestCase):
    ZH_SOUP = (
        "<html><body><p>顾天明和苏慕容破天荒地提早回了家看着满桌子的菜"
        "什么山珍海味鲍鱼龙虾应有尽有顾言嘴角一抽地向自己爸妈问道</p>"
        "</body></html>"
    )

    def test_echo_retried_then_accepted(self):
        eng = EchoThenGoodEngine(echo_times=1)
        t = Translator(eng, max_tries=3, consistency_config={}, segment_mode=False)
        with mock.patch("time.sleep"):
            out = t.translate_html(BeautifulSoup(self.ZH_SOUP, "html.parser"),
                                   chapter_number=1)
        self.assertEqual(eng.calls, 2)
        self.assertIn("Bản dịch tiếng Việt", out)
        self.assertNotRegex(out, r"[\u4e00-\u9fff]")
        # the retry used the untranslated-specific prompt
        self.assertIn("REJECTED", eng.last_inputs[1])

    def test_untranslated_bypasses_max_tries_but_stoppable(self):
        eng = EchoThenGoodEngine(echo_times=10 ** 9)  # never translates
        t = Translator(eng, max_tries=3, consistency_config={})
        with mock.patch("time.sleep"):
            with self.assertRaises(_TranslationStopped):
                t.translate_html(
                    BeautifulSoup(self.ZH_SOUP, "html.parser"),
                    chapter_number=1,
                    should_stop=lambda: eng.calls >= 5,
                )
        # 5 attempts despite max_tries=3: untranslated never gives up on its own
        self.assertEqual(eng.calls, 5)

    def test_manual_queue_recorded_periodically_while_stuck(self):
        import pytb.translate.chunks as tr_mod

        eng = EchoThenGoodEngine(echo_times=10 ** 9)
        t = Translator(eng, max_tries=3, consistency_config={}, segment_mode=False)
        with mock.patch("time.sleep"), \
                mock.patch.object(t, "_record_manual_translation_task") as rec, \
                mock.patch.object(tr_mod, "UNTRANSLATED_MANUAL_QUEUE_EVERY", 3):
            with self.assertRaises(_TranslationStopped):
                t.translate_html(
                    BeautifulSoup(self.ZH_SOUP, "html.parser"),
                    chapter_number=1,
                    should_stop=lambda: eng.calls >= 7,
                )
        # streaks 3 and 6 hit the periodic record; the loop keeps retrying
        self.assertEqual(rec.call_count, 2)
        self.assertEqual(eng.calls, 7)


class SizeEchoEngine(TranslationEngine):
    """Copy-mode above a CJK size threshold: exactly what a 'lite' model does
    when a whole chapter is handed over in one request, while the same text in
    smaller pieces gets translated."""

    def __init__(self, echo_above_cjk=1200):
        super().__init__(from_lang="ZH", to_lang="VI")
        self.echo_above_cjk = echo_above_cjk
        self.calls = 0

    def supports_batch(self):
        return False

    @staticmethod
    def _vi_segment(length: int) -> str:
        """Vietnamese filler of the same length (length guards stay happy)."""
        base = "nội dung bản dịch tiếng Việt "
        reps = max(1, (length // len(base)) + 1)
        return (base * reps)[:length]

    def translate(self, text):
        self.calls += 1
        visible = re.sub(r"<[^>]+>", "", text)
        if len(re.findall(r"[\u4e00-\u9fff]", visible)) > self.echo_above_cjk:
            return text  # echo the source instead of translating
        # translate every text node (including one that does not follow a tag)
        return "".join(
            piece if piece.startswith("<") else self._vi_segment(len(piece))
            for piece in re.split(r"(<[^>]+>)", text)
        )


class TestEchoSplit(unittest.TestCase):
    """A chunk that keeps echoing is split in half and each part retried."""

    PARA = "<p>" + "测试段落内容继续写下去" * 30 + "</p>"  # 330 CJK chars each
    BIG = "<h2>第43章 测试章节</h2>" + PARA * 6

    def test_big_enough_to_be_split(self):
        import pytb.translate.chunks as tr_mod

        self.assertGreaterEqual(len(self.BIG), tr_mod.ECHO_SPLIT_MIN_CHARS * 2)
        # the engine only copies the *whole* chapter (its CJK count); any part
        # is bounded by the split size, so the fixture exercises one split
        self.assertGreater(len(re.findall(r"[\u4e00-\u9fff]", self.BIG)), 1900)

    def test_large_echoing_chunk_is_split_then_translated(self):
        eng = SizeEchoEngine(echo_above_cjk=1900)  # only the whole chunk echoes
        t = Translator(eng, consistency_config={})
        with mock.patch("time.sleep"):
            out = t._translate_chunk(
                self.BIG,
                chapter_number=43,
                should_stop=lambda: eng.calls >= 20,  # fail loudly, never hang
            )
        self.assertEqual(t.stats["echo_split_events"], 1)
        # 3 echoing attempts on the whole chunk, then one call per part
        self.assertGreaterEqual(eng.calls, 5)
        self.assertNotRegex(out, r"[\u4e00-\u9fff]")
        self.assertEqual(out.count("<p>"), self.BIG.count("<p>"))
        self.assertIn("bản dịch tiếng Việt", out)

    def test_a_short_chunk_gives_up_instead_of_looping(self):
        # A chunk this short cannot be split, so an endless echo loop would hang
        # the chapter (measured: 213 000 attempts on a 3-char segment). It keeps
        # the answer after SHORT_UNTRANSLATED_MAX_ATTEMPTS and is queued.
        soup = BeautifulSoup(
            "<html><body><p>"
            "小块中文内容虽然不大但是足够触发未翻译检测因此会一直重试下去"
            "</p></body></html>",
            "html.parser",
        )
        eng = SizeEchoEngine(echo_above_cjk=0)  # always copy-mode
        t = Translator(eng, consistency_config={})
        with mock.patch("time.sleep"), mock.patch(
            "pytb.translate.chunks.ChunksMixin._record_manual_translation_task"
        ) as queued:
            out = t.translate_html(soup, chapter_number=1)
        self.assertEqual(t.stats["echo_split_events"], 0)
        # Bounded, not endless: a couple of extra calls come from the
        # paragraph-repair pass around the chunk loop.
        self.assertLessEqual(eng.calls, SHORT_UNTRANSLATED_MAX_ATTEMPTS + 2)
        self.assertEqual(queued.call_count, 1)
        self.assertIn("小块中文内容", out)  # the source, kept, never dropped

    def test_split_hands_should_stop_to_each_part(self):
        eng = SizeEchoEngine(echo_above_cjk=1200)
        t = Translator(eng, consistency_config={})
        with mock.patch("time.sleep"):
            with self.assertRaises(_TranslationStopped):
                t._translate_chunk(
                    self.BIG,
                    chapter_number=43,
                    should_stop=lambda: eng.calls >= 4,
                )
        self.assertEqual(t.stats["echo_split_events"], 1)
        self.assertEqual(eng.calls, 4)  # stopped between parts, not mid-book

    def test_split_is_bounded_and_source_is_never_returned(self):
        import pytb.translate.chunks as tr_mod

        huge = "<h2>第43章 测试章节</h2>" + self.PARA * 21  # ~7000 chars
        eng = SizeEchoEngine(echo_above_cjk=0)  # echoes everything
        t = Translator(eng, consistency_config={})
        with mock.patch("time.sleep"):
            with self.assertRaises(_TranslationStopped):
                t._translate_chunk(
                    huge,
                    chapter_number=43,
                    should_stop=lambda: eng.calls >= 30,
                )
        self.assertGreaterEqual(t.stats["echo_split_events"], 1)
        # depth-capped: at most 1 + 2 + 4 splits before pieces are small
        self.assertLessEqual(
            t.stats["echo_split_events"],
            sum(2 ** d for d in range(tr_mod.ECHO_SPLIT_MAX_DEPTH)),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
