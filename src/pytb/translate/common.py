"""Thresholds, regexes and helpers shared by the translation mixins.

These used to sit at the top of ``translator.py``; they are unchanged, only
moved so the class below can be split without copying them."""

import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime
from difflib import SequenceMatcher

from tqdm import tqdm

from ..calque import detect_hanviet_calque, find_calque_markers
from ..html_utils import assemble_html, extract_html_content, split_html, split_html_with_metadata
from ..global_rules import GlobalRulesManager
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

DEFAULT_MAX_TRIES = 0

REQUEST_TIMEOUT = 2

BACKOFF_MULTIPLIER = 1.5

MAX_BACKOFF_SECONDS = 60

FALLBACK_MAX_CHUNK_SIZE = 3500

DEFAULT_PARAGRAPH_COMPLETENESS_RATIO = 0.90

HTML_TAG_PATTERN = re.compile(r"</?[A-Za-z][^>]*>|<![^>]*>|<\?[^>]*\?>")

DEFAULT_MANUAL_REVIEW_FILE = "manual_translation_queue.jsonl"

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")

_LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)

# Latin-script letters, Vietnamese diacritics included (Latin-1 Supplement,
# Latin Extended-A, Latin Extended Additional). ``_LETTER_RE`` is not usable for
# this: Han characters are letters too, so "no letters at all" would never hold
# for the Chinese we are trying to detect.
_LATIN_RE = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]")

# A verbatim run of source Chinese this long inside an otherwise translated
# paragraph means the model pasted the source next to its translation
# ("原文 -> bản dịch"). Book titles kept in Chinese are shorter than this.
UNTRANSLATED_COPY_MIN_RUN = 8

UNTRANSLATED_CJK_MIN_SOURCE_CHARS = 20

UNTRANSLATED_CJK_MAX_REMAIN_CHARS = 10

UNTRANSLATED_CJK_MAX_REMAIN_RATIO = 0.05

UNTRANSLATED_CJK_LEAK_RATIO = 0.20

UNTRANSLATED_CJK_LEAK_MIN_CHARS = 4

UNTRANSLATED_ECHO_MIN_VISIBLE_CHARS = 50

UNTRANSLATED_ECHO_MAX_SIMILARITY = 0.97

UNTRANSLATED_MANUAL_QUEUE_EVERY = 50

# A one-line segment ("「嗯。」") cannot be split and cannot be retried forever:
# when the model refuses it this many times in a row, the answer is taken and
# the chunk goes to the manual-review queue. Without the cap a single stubborn
# short line hangs the chapter (measured: 213 000 attempts in one test).
SHORT_UNTRANSLATED_MAX_ATTEMPTS = 3

ECHO_SPLIT_AFTER_ATTEMPTS = 3

ECHO_SPLIT_MIN_CHARS = 800

ECHO_SPLIT_MAX_DEPTH = 3

HTTP500_MANUAL_RECORDS_PER_CHUNK = 3

PINYIN_UNKNOWN_AUTO_WHITELIST_AFTER = 3

PINYIN_MAPPING_REFUSAL_AFTER = 3

MONITOR_TEXT_MAX = 20000

def _clip_monitor_text(text: str) -> str:
    text = text or ""
    if len(text) <= MONITOR_TEXT_MAX:
        return text
    return text[:MONITOR_TEXT_MAX] + "\n… (đã cắt bớt phần còn lại)"

_SOURCE_END_RE = re.compile(r"[。！？…”』」!?]$")

_OUTPUT_END_RE = re.compile(r"[.!?…:;”。！？」』\"’)\]]$")

def _looks_truncated(source_text: str, output_text: str) -> bool:
    """True when a translated segment looks cut off mid-sentence.

    A max_tokens cut keeps every number, so only the sentence ending tells the
    story: the source finishes (它。 / ！ / ”) while the translation just stops.
    Vietnamese sentences essentially always end in punctuation, so a missing
    terminator on a real sentence is a cut — the id is retried (bounded) and
    handed to the chunk pipeline if it keeps happening.
    """
    src = (source_text or "").strip()
    out = (output_text or "").strip()
    if len(src) < 8 or not out:
        return False                 # too short to judge
    if not _SOURCE_END_RE.search(src):
        return False                 # source itself runs into the next segment
    return not _OUTPUT_END_RE.search(out)

SEGMENT_HANDOFF_AFTER = 2

# A transport failure (timeout, 5xx, reset connection) is retried forever by
# default, like the chunk pipeline. That is right for a flaky proxy and wrong for
# an endpoint that is simply dead: the job would sit at "running" with no error
# forever. After this many *consecutive* failures on the same group the job fails
# with the engine's own message, which is what the user can act on.
SEGMENT_TRANSPORT_MAX_ATTEMPTS = 12

SEGMENT_MAP_SPLIT_AFTER = 3

SEGMENT_GROUP_MAX_SPLIT_DEPTH = 4

class _UntranslatedOutput(ValueError):
    """Model echoed the source instead of translating.

    Unlike structural failures this error bypasses ``max_tries`` and retries
    indefinitely (until success or an explicit stop), so an echo can never
    slip into the output by exhausting the retry budget.
    """

class _PinyinOutput(_UntranslatedOutput):
    """Person names written as pinyin/romanized Chinese.

    Same never-accept policy as an echo (it *is* a piece of the source
    language reaching the reader); ``names`` are the offending forms so the
    retry prompt can show their known corrections inline.
    """

    def __init__(self, message: str, names: list[str] | None = None):
        super().__init__(message)
        self.names = list(names or [])

class _CalqueOutput(_UntranslatedOutput):
    """Chunk rendered as a word-by-word Hán-Việt calque.

    Same never-accept policy as an echo (it *is* the source language wearing
    Vietnamese letters, so it must never reach the reader); ``hits`` are the
    marker words found so the retry prompt can point at them.
    """

    def __init__(self, message: str, hits: list[str] | None = None):
        super().__init__(message)
        self.hits = list(hits or [])

class _TranslationStopped(Exception):
    """Raised inside the translation loop when a stop was requested.

    Lets callers that pass ``should_stop`` (e.g. the web UI) abort a running
    job promptly, without waiting for the current chapter/retry to finish.
    """

_TAG_NAME_RE = re.compile(r"^<(/?)([A-Za-z][A-Za-z0-9]*)")

def _normalize_tag_name(tag: str) -> str:
    """Reduce a tag to its name (drop attributes) for structural comparison."""
    match = _TAG_NAME_RE.match(tag or "")
    if not match:
        return tag
    slash, name = match.group(1), match.group(2).lower()
    return f"<{slash}{name}>"

_WRAPPER_REPAIR_TAGS = ("div", "section", "body",
                        "h1", "h2", "h3", "h4", "h5", "h6")

def _count_tag_kind(text: str, tag: str):
    """Return (open_count, close_count) for a given tag name in ``text``."""
    opens = closes = 0
    for raw in HTML_TAG_PATTERN.findall(text or ""):
        norm = _normalize_tag_name(raw)
        if norm == f"<{tag}>":
            opens += 1
        elif norm == f"</{tag}>":
            closes += 1
    return opens, closes

def _repair_wrapper_balance(source: str, out: str) -> str:
    """Strip wrapper tags (div/section/body, h1-h6) the model added beyond the
    source chunk's own open/close balance, so chunks reassemble into valid
    HTML.  The heading case: the model re-wraps the kept 第N章 title in its own
    <h2> pair (or just re-opens it), which with retries unlimited used to spin
    a now-removed structure guard on chapter 146 forever.

    Only *surplus* wrapper tags are removed; a tag the model genuinely dropped
    stays dropped (there is no structural-equality guard any more).
    """
    if not out:
        return out
    result = out
    for tag in _WRAPPER_REPAIR_TAGS:
        src_open, src_close = _count_tag_kind(source, tag)
        _, out_close = _count_tag_kind(result, tag)

        # Models often "complete" the document by appending closing wrappers
        # (e.g. </section></div>) at the end of a chunk. Strip the surplus.
        for _ in range(out_close - src_close):
            idx = result.lower().rfind(f"</{tag}")
            if idx == -1:
                break
            end = result.find(">", idx)
            if end == -1:
                break
            result = result[:idx] + result[end + 1:]

        # Mirror handling for surplus opening wrappers added at the start.
        out_open, _ = _count_tag_kind(result, tag)
        for _ in range(out_open - src_open):
            idx = result.lower().find(f"<{tag}")
            if idx == -1:
                break
            end = result.find(">", idx)
            if end == -1:
                break
            result = result[:idx] + result[end + 1:]
    return _repair_surplus_closes(source, result)

def _tag_name_of(raw: str) -> str:
    """Lower-cased tag name of a raw tag match (``</P >`` -> ``p``)."""
    match = _TAG_NAME_RE.match(raw or "")
    return match.group(2).lower() if match else ""

def _tag_balance(text: str) -> dict[str, list[int]]:
    """Per-tag open/close counts; self-closing tags count as neither."""
    counts: dict[str, list[int]] = {}
    for raw in HTML_TAG_PATTERN.findall(text or ""):
        name = _tag_name_of(raw)
        if not name:
            continue
        entry = counts.setdefault(name, [0, 0])
        if raw.startswith("</"):
            entry[1] += 1
        elif not raw.endswith("/>"):
            entry[0] += 1
    return counts

def _repair_surplus_closes(source: str, out: str) -> str:
    """Drop closing tags the model emitted without a matching opening tag.

    Paragraph (and other block) boundaries are excluded from the structural
    check, so a stray extra ``</p>`` used to pass every guard and be written
    into the epub as ill-formed XHTML — which then fails to render.  Strip the
    surplus instead of retrying a chunk that is otherwise perfect.

    The source chunk is the authoritative balance:

    * source balanced for the tag → the output must balance itself too;
    * source split mid-element → it keeps the closing tag the previous chunk
      opened, so the output may hold exactly the closes the source holds.
    """
    if not out:
        return out
    src_counts = _tag_balance(source)
    result = out
    repaired: dict[str, int] = {}
    for name, (out_open, out_close) in _tag_balance(out).items():
        src_open, src_close = src_counts.get(name, [0, 0])
        target = out_open if src_open == src_close else src_close
        excess = out_close - target
        if excess <= 0:
            continue
        pattern = re.compile(rf"</{re.escape(name)}\s*>", re.IGNORECASE)
        for _ in range(excess):
            matches = list(pattern.finditer(result))
            if not matches:
                break
            last = matches[-1]
            result = result[:last.start()] + result[last.end():]
            repaired[name] = repaired.get(name, 0) + 1
    if repaired:
        logging.warning(
            "Auto-repaired surplus closing tags: %s",
            ", ".join(f"{k}\u00d7{v}" for k, v in sorted(repaired.items())),
        )
    return result

# A letter before the "p" means another word or tag: "</sup>" is not a "</p>".
_BARE_P_CLOSE_RE = re.compile(r"(?<![A-Za-z0-9</;])p(?:>|&gt;)", re.IGNORECASE)

def _repair_bare_p_close(source: str, out: str) -> str:
    """Restore ``</p>`` where the model emitted a mangled ``p>``/``p&gt;``.

    Only runs when the source chunk itself contains ``<p``: a paragraph-free
    source can never legitimately produce a paragraph closer, so prose that
    merely contains the letters "p" + ">" is left untouched.
    """
    if not out or "<p" not in (source or ""):
        return out
    repaired, count = _BARE_P_CLOSE_RE.subn("</p>", out)
    if count:
        logging.warning("Auto-repaired mangled </p> (bare p>): %d", count)
    return repaired
