"""Output validation and repair: what the model returned versus what the
source says must be there, before anything is written."""

import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime
from difflib import SequenceMatcher
from typing import Callable

from tqdm import tqdm

from ..calque import detect_hanviet_calque, find_calque_markers
from ..global_rules import GlobalRulesManager
from ..html_utils import assemble_html, extract_html_content, split_html, split_html_with_metadata
from ..logging_utils import log_consistency_event, log_text
from ..segmenter import (
    DEFAULT_SEGMENT_MAX_CHARS,
    DEFAULT_SEGMENT_MAX_SEGMENTS,
    Segment,
    SegmentMapError,
    build_payload,
    build_requests,
    parse_segment_output,
    segment_html,
)

from .common import (  # noqa: F401  (shared thresholds)
    HTML_TAG_PATTERN,
    UNTRANSLATED_CJK_LEAK_MIN_CHARS,
    UNTRANSLATED_CJK_MAX_REMAIN_CHARS,
    UNTRANSLATED_CJK_MAX_REMAIN_RATIO,
    UNTRANSLATED_CJK_MIN_SOURCE_CHARS,
    UNTRANSLATED_COPY_MIN_RUN,
    UNTRANSLATED_ECHO_MAX_SIMILARITY,
    UNTRANSLATED_ECHO_MIN_VISIBLE_CHARS,
    _CJK_RE,
    _LATIN_RE,
    _LETTER_RE,
    _repair_bare_p_close,
)

_QUOTED_SPAN_RE = re.compile(
    r'[「『【"“]([^「」『』【】"“”]{1,60})[」』】"”]'
)
# "原文 -> bản dịch": the arrow is the giveaway, whatever the source run length
# (measured: 【任筝】：咋回事儿啊？ is 5 Han chars, under the 8-char copy rule).
_COPY_ARROW_RE = re.compile(r"\s*(?:->|=>|→|-\s*&gt;|=\s*&gt;)\s*")


class RepairMixin:
    """Rejecting and repairing a model answer before it reaches the book."""

    @staticmethod
    def _normalize_model_output(output: str, source_text: str) -> str:
        if not output:
            return output

        normalized = output.strip()

        # Some models wrap output in markdown fences even when instructed not to.
        if normalized.startswith("```"):
            normalized = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", normalized)
            normalized = re.sub(r"\s*```$", "", normalized)

        # WebAI responses can contain markdown-escaped HTML (e.g. \<tag\>, \_).
        # Unescape only characters that commonly corrupt HTML/XML fragments.
        if "<" in source_text and any(token in normalized for token in ("\\<", "\\>", "\\_", "\\#", "\\!")):
            normalized = re.sub(r"\\([<>_#!])", r"\1", normalized)

        # Some models rewrite attribute URLs into markdown links, e.g.
        # href="[http://a.com](http://a.com)" which must be restored.
        if "<" in source_text and "[http" in normalized:
            normalized = re.sub(
                r'([\w:-]+)="\[(https?://[^\]\s]+)\]\((https?://[^)\s]+)\)"',
                lambda m: f'{m.group(1)}="{m.group(2)}"' if m.group(2) == m.group(3) else m.group(0),
                normalized,
            )

        # If source uses entity-escaped double-angle markers (&lt;&lt;...&gt;&gt;),
        # keep that style in output to avoid malformed HTML/text parsing later.
        source_uses_entity_brackets = "&lt;&lt;" in source_text and "&gt;&gt;" in source_text
        if source_uses_entity_brackets and ("<<" in normalized or ">>" in normalized):
            normalized = normalized.replace("<<", "&lt;&lt;").replace(">>", "&gt;&gt;")

        # Restore paragraph closers the model mangled ("p>" instead of "</p>").
        normalized = _repair_bare_p_close(source_text, normalized)

        return normalized

    @staticmethod
    def _is_html_tag_missing(source_text: str, output_text: str) -> bool:
        source_has_tag = bool(HTML_TAG_PATTERN.search(source_text or ""))
        output_has_tag = bool(HTML_TAG_PATTERN.search(output_text or ""))
        val = source_has_tag and not output_has_tag
        if val:
            logging.warning("HTML tag missing in output")
            logging.warning("Source text with tags:\n%.500s...", source_text)
            logging.warning("Output text:\n%.500s...", output_text)
        return val

    def _has_paragraph_completeness_mismatch(
        self,
        source_text: str,
        output_text: str,
    ) -> bool:
        """Reject truncated output while allowing a small amount of paragraph merging.

        Paragraph boundaries are not checked by the tag guard, but a response
        that ends halfway through a chunk commonly loses many of them.  Require the translated response to retain at least the
        configured fraction of source paragraphs.
        """
        source_count = len(re.findall(r"<p\b", source_text or "", re.IGNORECASE))
        if source_count < 2:
            return False

        output_count = len(re.findall(r"<p\b", output_text or "", re.IGNORECASE))
        minimum = max(1, int(source_count * self.paragraph_completeness_ratio + 0.999999))
        if output_count >= minimum:
            return False

        logging.warning(
            "Translation lost too many paragraphs | source=%s | output=%s | minimum=%s",
            source_count,
            output_count,
            minimum,
        )
        logging.warning("Source text with tags:\n%.500s...", source_text)
        logging.warning("Output text with tags:\n%.500s...", output_text)
        return True

    def _detect_pinyin_names(self, source_text: str, output_text: str) -> list[str]:
        """Person names written as pinyin in a translated chunk.

        Only Chinese-source chunks are checked (elsewhere pinyin cannot be a
        leak), and every hit is parked as pending plus offered to the repair
        pass once per run — the retry then carries the correction, and later
        chapters get it through the glossary block."""
        if not self.pinyin_check or self.global_rules is None:
            return []
        if not output_text:
            return []
        source_visible = HTML_TAG_PATTERN.sub("", source_text or "")
        if not _CJK_RE.search(source_visible):
            return []                      # not a Chinese source at all
        hits = self.global_rules.detect_pinyin_names(
            HTML_TAG_PATTERN.sub("", output_text)
        )
        if not hits:
            return []
        for name in hits:
            self.global_rules.add_pending(name, "pinyin")
        log_consistency_event("PINYIN_DETECTED", ", ".join(hits[:8]))
        self._maybe_repair_pending_names(source_visible)
        return hits

    # Target languages that legitimately use Han characters: for those the
    # checks below would reject a correct answer.
    _HAN_TARGET = ("chinese", "中文", "japanese", "kana", "kanji", "korean",
                   "tiếng trung", "tiếng nhật", "tiếng hàn")
    # Codes match whole words only ("ja" is also inside "Azerbaijani").
    _HAN_TARGET_CODES = frozenset({"zh", "cn", "ja", "jp", "ko", "kr"})

    def _target_keeps_han(self) -> bool:
        lang = str(getattr(self.engine, "to_lang", "") or "").strip().lower()
        return any(word in lang for word in self._HAN_TARGET) or not (
            self._HAN_TARGET_CODES.isdisjoint(re.split(r"[^a-z]+", lang))
        )

    def _cjk_output_is_a_leak(self, src_vis: str, out_vis: str) -> bool:
        """Chinese that survived *as Chinese* — no translation of that piece.

        Two shapes slip past the budgets above, and both reach the reader as raw
        Chinese inside a Vietnamese paragraph (measured on 重燃青葱时代: 217 lines
        in 120 chapters, plus 87 pasted source/translation pairs in 44):

        1. a whole line left as it was ("好。", "唔—", "唔————这个——"): 1-3
           characters, so neither the 20-char source gate nor the 4-char ratio
           gate ever looked at it. If the output has Chinese and no Latin
           letter at all, nothing was translated — length is irrelevant.
        2. the model answering "原文 -> bản dịch": the source Chinese is pasted
           next to a translation. A verbatim source run of 8+ characters inside
           the output is that paste; a kept book title is shorter.

        A kept proper noun inside a translated sentence stays tolerated (up to
        10 chars / 5 %, see the gates above).
        """
        if self._target_keeps_han():
            return False
        if _CJK_RE.search(out_vis) and not _LATIN_RE.search(out_vis):
            return True
        if _LATIN_RE.search(out_vis):
            for run in re.findall(r"[㐀-䶿一-鿿]{"
                                 + str(UNTRANSLATED_COPY_MIN_RUN) + r",}", src_vis):
                if run in out_vis:
                    return True
        # Quoted speech is always translatable, so Chinese inside the quotation
        # marks is a leftover even when the sentence around it is translated
        # (measured: "「哦，谢谢。」Lý Lạc nhìn mấy chiêu trò…" — 3 Han chars, under
        # every budget). Bracketed titles (《...》) stay tolerated on purpose.
        for span in _QUOTED_SPAN_RE.findall(out_vis):
            if _CJK_RE.search(span):
                return True
        head = _COPY_ARROW_RE.split(out_vis, 1)
        if len(head) > 1 and _CJK_RE.search(head[0]):
            return True
        # Source pasted *beside* its translation without an arrow: the whole
        # source sentence appears verbatim in an output that also has Latin
        # letters ("【以上】 Hết lời.", "5月31日，晚上十点半。 Ngày 31 tháng 5…").
        # A paragraph that *is* just a kept title has no Latin letter, so the
        # bare-title tolerance above still holds.
        if _LATIN_RE.search(out_vis) and len(_CJK_RE.findall(src_vis)) >= 2:
            core = re.sub(r"\s+", "", src_vis)
            if core and core in re.sub(r"\s+", "", out_vis):
                return True
        return False

    def _has_untranslated_content(self, source_text: str, output_text: str) -> bool:
        """True when the model echoed the source instead of translating it.

        Tags are stripped before comparison (attribute values legitimately stay
        untouched), then two layers apply:

        1. CJK residue: the source held substantial Chinese but the output
           still carries more than a tolerated residue (proper nouns etc.).
        2. Near-verbatim echo (language-agnostic): long visible texts that are
           almost identical -- also catches e.g. EN->VI echoes of English.
           Pure number/punctuation chunks are exempt (translating them
           legitimately returns the same text).
        """
        if not source_text or not output_text:
            return False
        src_vis = HTML_TAG_PATTERN.sub("", source_text or "").strip()
        out_vis = HTML_TAG_PATTERN.sub("", output_text or "").strip()
        if not src_vis or not out_vis:
            return False

        src_cjk = len(_CJK_RE.findall(src_vis))
        # Han characters are the correct answer there, not a residue.
        count_residue = not self._target_keeps_han()
        if count_residue and src_cjk >= UNTRANSLATED_CJK_MIN_SOURCE_CHARS:
            out_cjk = len(_CJK_RE.findall(out_vis))
            if (
                out_cjk > UNTRANSLATED_CJK_MAX_REMAIN_CHARS
                and out_cjk > UNTRANSLATED_CJK_MAX_REMAIN_RATIO * src_cjk
            ):
                logging.warning(
                    "Untranslated Chinese remains | source_cjk=%s | output_cjk=%s",
                    src_cjk,
                    out_cjk,
                )
                logging.warning("Source text with tags:\n%.500s...", source_text)
                logging.warning("Output text:\n%.500s...", output_text)
                return True

        # Output-side ratio, per segment: half-translated paragraphs keep the
        # residue under the budget above (10 chars, 5% of a long source) while
        # the reader still sees whole Chinese sentences in the book.
        out_cjk = len(_CJK_RE.findall(out_vis))
        visible = len(re.sub(r"\s+", "", out_vis))
        if count_residue and visible and out_cjk >= UNTRANSLATED_CJK_LEAK_MIN_CHARS:
            ratio = out_cjk / visible
            if ratio > self.max_cjk_ratio:
                logging.warning(
                    "Segment is still %.0f%% Chinese (%s/%s chars) — retrying",
                    ratio * 100,
                    out_cjk,
                    visible,
                )
                logging.warning("Output text:\n%.500s...", output_text)
                return True

        if src_cjk and self._cjk_output_is_a_leak(src_vis, out_vis):
            logging.warning(
                "Segment came back as Chinese (no translation) | src_cjk=%s | out_cjk=%s",
                src_cjk,
                len(_CJK_RE.findall(out_vis)),
            )
            logging.warning("Source text with tags:\n%.500s...", source_text)
            logging.warning("Output text:\n%.500s...", output_text)
            return True

        if len(src_vis) >= UNTRANSLATED_ECHO_MIN_VISIBLE_CHARS and (
            _LETTER_RE.search(src_vis) or _CJK_RE.search(src_vis)
        ):
            similarity = SequenceMatcher(None, src_vis, out_vis).ratio()
            if similarity >= UNTRANSLATED_ECHO_MAX_SIMILARITY:
                logging.warning(
                    "Output echoes source (untranslated) | similarity=%.4f",
                    similarity,
                )
                logging.warning("Source text with tags:\n%.500s...", source_text)
                logging.warning("Output text:\n%.500s...", output_text)
                return True
        return False

    def _detect_hanviet_calque(self, source_text: str, output_text: str) -> list[str]:
        """Marker words proving the chunk is a word-by-word Hán-Việt calque.

        The detection itself (Chinese-source gate, marker lookaheads,
        four-hits/two-distinct thresholds) lives in ``translator.calque``
        so offline verify scripts can run the very same check; this wrapper
        applies the ``calque_check`` switch and logs the offending texts.
        Returns the sorted marker set when the chunk must be rejected, []
        when it is acceptable.
        """
        if not self.calque_check or not source_text or not output_text:
            return []
        hits = detect_hanviet_calque(source_text, output_text)
        if hits:
            logging.warning(
                "Hán-Việt calque detected | hits=%d | distinct=%d | markers=%s",
                len(find_calque_markers(output_text)),
                len(hits),
                ", ".join(hits),
            )
            logging.warning("Source text with tags:\n%.500s...", source_text)
            logging.warning("Output text:\n%.500s...", output_text)
        return hits
