import time
import logging
import re
import hashlib
import os
import json
from datetime import datetime
from difflib import SequenceMatcher
from typing import Callable
from tqdm import tqdm

from .html_utils import extract_html_content, split_html, split_html_with_metadata, assemble_html
from .logging_utils import log_text, log_consistency_event
from .global_rules import GlobalRulesManager
# Markers/thresholds live in translator.calque so offline verify scripts can
# run the exact check the job applies (no second, drifting copy of the list).
from .calque import find_calque_markers, detect_hanviet_calque
# Text-node segmentation: the model translates numbered JSON segments and the
# chapter is rebuilt by substitution, so HTML is never sent to it.
from .segmenter import (
    DEFAULT_SEGMENT_MAX_CHARS,
    DEFAULT_SEGMENT_MAX_SEGMENTS,
    Segment,
    SegmentMapError,
    build_payload,
    build_requests,
    parse_segment_output,
    segment_html,
)

# Retry budget per chunk.  0 (the default) means UNLIMITED: a chunk is
# retried until it translates or the caller asks to stop — a bad output is
# never written just because a budget ran out.  A positive value bounds the
# structural failures only; an echo/pinyin output still bypasses it
# (see _UntranslatedOutput).
DEFAULT_MAX_TRIES = 0
REQUEST_TIMEOUT = 2
BACKOFF_MULTIPLIER = 1.5
MAX_BACKOFF_SECONDS = 60
FALLBACK_MAX_CHUNK_SIZE = 3500
DEFAULT_HTML_STRUCTURE_MIN_SIMILARITY = 0.90
DEFAULT_PARAGRAPH_COMPLETENESS_RATIO = 0.90
HTML_TAG_PATTERN = re.compile(r"</?[A-Za-z][^>]*>|<![^>]*>|<\?[^>]*\?>")
DEFAULT_MANUAL_REVIEW_FILE = "manual_translation_queue.jsonl"

# Guard against model outputs that echo the source instead of translating.
# A verbatim (or near-verbatim) echo keeps every HTML tag intact, so the
# structural guards above accept it -- these thresholds catch it instead.
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)
# Only chunks with substantial source CJK are subject to the residue check...
UNTRANSLATED_CJK_MIN_SOURCE_CHARS = 20
# ...and a small residue is tolerated (proper nouns the model kept on purpose).
UNTRANSLATED_CJK_MAX_REMAIN_CHARS = 10
UNTRANSLATED_CJK_MAX_REMAIN_RATIO = 0.05
# Language-agnostic echo check (also catches EN->VI echoes of English text).
UNTRANSLATED_ECHO_MIN_VISIBLE_CHARS = 50
UNTRANSLATED_ECHO_MAX_SIMILARITY = 0.97
# By default a chunk retries indefinitely (user choice: never accept an
# echo into the output), but every Nth consecutive failure is recorded for
# manual review so stuck chunks stay visible instead of burning silently.
UNTRANSLATED_MANUAL_QUEUE_EVERY = 50
# A chunk that keeps echoing the source is split after a few identical
# failures: a whole chapter is copied back verbatim far more often than a
# smaller piece of it (measured ~80-100% echo for a full chapter against
# under 10% for its halves), so smaller parts usually escape the copy loop.
# Parts are retried exactly the same way, so an echo still never reaches the
# output book.
ECHO_SPLIT_AFTER_ATTEMPTS = 3
ECHO_SPLIT_MIN_CHARS = 800
ECHO_SPLIT_MAX_DEPTH = 3
# Repeated WebAI HTTP 500 silent aborts also retry (skipping the chunk would
# write the source text into the output); this caps how many of them are
# appended to the manual-review queue per chunk.
HTTP500_MANUAL_RECORDS_PER_CHUNK = 3
# Pinyin failures retry the same way, but a form the glossary cannot correct
# (repair gave nothing, or the engine cannot repair at all) must not spin
# forever: after this many consecutive failures it is accepted into the
# whitelist.  A wrong-but-legible name beats a hung job, and the whitelist
# only ever grows from names we already tried to fix.
PINYIN_UNKNOWN_AUTO_WHITELIST_AFTER = 3
# A pinyin form the glossary CAN correct must not spin either: when the model
# refuses the SAME correction this many times in a row the mapping is wrong
# for this context (two names can read alike — 瑶瑶 is legitimately rendered
# "Dao Dao" while the glossary mapped that form onto 迟笨笨). The mapping is
# then dropped, the form sanctioned and the chunk retried plainly: a
# consistent legible name beats a hung job.
PINYIN_MAPPING_REFUSAL_AFTER = 3

# Segment mode: a segment that keeps failing (broken JSON id, echo, pinyin,
# calque) is handed to the chunk pipeline after this many rejections — that
# path owns the whitelist/repair policy, so no segment can loop forever.
# Live-monitor text cap. The monitor shows the request, the answer and the
# rebuilt markup so a bad chunk can be diagnosed without reading the code;
# anything longer is clipped with a visible marker instead of a silent cut.
MONITOR_TEXT_MAX = 20000


def _clip_monitor_text(text: str) -> str:
    text = text or ""
    if len(text) <= MONITOR_TEXT_MAX:
        return text
    return text[:MONITOR_TEXT_MAX] + "\n… (đã cắt bớt phần còn lại)"


# A model answer cut by max_tokens loses the tail of its last line while still
# carrying every number, so the count check cannot see it.  These two patterns
# compare the sentence ending of the source and its translation.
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
# A segment batch whose ids keep coming back wrong is halved so the model has
# less JSON to get right; the depth cap stops pathological recursion.
SEGMENT_MAP_SPLIT_AFTER = 3
SEGMENT_GROUP_MAX_SPLIT_DEPTH = 4

# A Hán-Việt calque (the model reading every Chinese character as its
# Sino-Vietnamese sound) is caught by the shared markers/thresholds in
# translator.calque -- see _detect_hanviet_calque below.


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

# Tags whose boundaries are allowed to change between source and translated
# output (paragraphs and page-anchor markers). Their presence/count is not
# treated as a structural break.
_IGNORABLE_STRUCTURE_TAGS = {
    "<p>", "</p>", "<br>", "<br/>", "<br />", "<a>", "</a>",
}


class _TranslationStopped(Exception):
    """Raised inside the translation loop when a stop was requested.

    Lets callers that pass ``should_stop`` (e.g. the web UI) abort a running
    job promptly, without waiting for the current chapter/retry to finish.
    """
_TAG_NAME_RE = re.compile(r"^<(/?)([A-Za-z][A-Za-z0-9]*)")

# Decisive attributes for EPUB structure. A change in any of these means the
# translated chunk is NOT structurally equivalent (e.g. a koboSpan id keeps the
# <span> name but its id anchors the Kobo reading CSS/JS -- dropping/renaming it
# silently corrupts the kepub).
_ID_RE = re.compile(r'\bid="([^"]*)"', re.IGNORECASE)
_HREF_RE = re.compile(r'\bhref="([^"]*)"', re.IGNORECASE)
_SRC_RE = re.compile(r'\bsrc="([^"]*)"', re.IGNORECASE)
_CLASS_RE = re.compile(r'\bclass="([^"]*)"', re.IGNORECASE)


def _normalize_tag_name(tag: str) -> str:
    """Reduce a tag to its name (drop attributes) for structural comparison."""
    match = _TAG_NAME_RE.match(tag or "")
    if not match:
        return tag
    slash, name = match.group(1), match.group(2).lower()
    return f"<{slash}{name}>"


def _tag_signature(tag: str) -> str:
    """Attribute-aware structure token used by the mismatch guard.

    Decisive attributes are folded into the token so a rewrite that keeps the
    tag *name* but changes an anchor is still caught:

      ``<span class="koboSpan" id="k1">`` -> ``<span#k1.koboSpan>``
      ``<a href="u">``                    -> ``<a@u>``
      ``<img src="x.png">``               -> ``<img@x.png>``
      ``<span class="koboSpan">``         -> ``<span.koboSpan>``
      ``<div>``                           -> ``<div>``

    Only the ``koboSpan`` class is decisive (generic span classes are ignored to
    avoid false positives); ``id`` is decisive for every tag, ``href``/``src``
    only for their respective elements.
    """
    m = _TAG_NAME_RE.match(tag or "")
    if not m:
        return tag
    slash, name = m.group(1), m.group(2).lower()
    if slash:  # closing tags carry no attributes
        return f"</{name}>"
    cls = _CLASS_RE.search(tag)
    kobo = bool(cls and "koboSpan" in cls.group(1))
    id_m = _ID_RE.search(tag)
    if id_m:
        # id is decisive for every tag; keep the koboSpan marker so a class
        # rewrite (koboSpan -> plain) with the id preserved is still caught.
        return f"<{name}#{id_m.group(1)}" + (".koboSpan" if kobo else "") + ">"
    if name == "a":
        href = _HREF_RE.search(tag)
        if href:
            return f"<{name}@{href.group(1)}>"
    if name == "img":
        src = _SRC_RE.search(tag)
        if src:
            return f"<{name}@{src.group(1)}>"
    if kobo:
        return f"<{name}.koboSpan>"
    return f"<{name}>"


def _structural_tags(tags) -> list:
    return [t for t in tags if t not in _IGNORABLE_STRUCTURE_TAGS]


# Wrapper tags a model may "complete" by adding extra open/close pairs at the
# boundaries of a chunk (e.g. appending </section></div> to close the chapter
# wrapper it saw opened at the top of the chunk), or re-wrap the kept 第N章
# heading in one more <h2> pair. These are repaired, not treated as a
# structural break, because the source chunk is the authoritative balance.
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
    <h2> pair (or just re-opens it), which — with retries unlimited — spun the
    structural guard on chapter 146 forever.

    Only *surplus* wrapper tags are removed. Tags the model genuinely dropped are
    intentionally left in place so ``_has_html_structure_mismatch`` still rejects
    the chunk (and the caller retries).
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


# A mangled paragraph closer: the model occasionally drops the "</" of "</p>",
# leaving the literal text "p>" (or its pre-escaped form "p&gt;") exactly where
# the closing tag belonged.  When the chunk is merged into the chapter document,
# bs4 escapes the raw form to "p&gt;" and -- because that "<p>" never closes --
# appends a matching run of stray "</p>" just before </body>, so one dropped
# "</" turns into visible junk in the rendered book.
#
# Paragraph tags are exempt from the structural guard (models may legitimately
# merge or split paragraphs), so a mangled closer passes every check unless it
# is repaired here.  The lookbehind skips real tags (</p>, <p>) and entity
# text (&lt;p&gt;).
_BARE_P_CLOSE_RE = re.compile(r"(?<![</;])p(?:>|&gt;)", re.IGNORECASE)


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


def _similarity_tags(tags) -> list:
    # Keep everything except paragraph AND line-break boundaries for sequence
    # similarity (models legitimately merge/split paragraphs and move <br>).
    return [t for t in tags if t not in ("<p>", "</p>", "<br>")]


class Translator:
    def __init__(
        self,
        engine,
        split_tag="<br>",
        illustration_manager=None,
        consistency_config: dict | None = None,
        fallback_max_chunk_size: int = FALLBACK_MAX_CHUNK_SIZE,
        max_tries: int | None = DEFAULT_MAX_TRIES,
        html_structure_min_similarity: float = DEFAULT_HTML_STRUCTURE_MIN_SIMILARITY,
        paragraph_completeness_ratio: float = DEFAULT_PARAGRAPH_COMPLETENESS_RATIO,
        global_rules_path: str | None = None,
        segment_mode: bool = True,
        segment_max_chars: int | None = None,
        segment_max_segments: int = DEFAULT_SEGMENT_MAX_SEGMENTS,
    ):
        self.engine = engine
        self.split_tag = split_tag
        self.illustration_manager = illustration_manager
        self.fallback_max_chunk_size = max(500, int(fallback_max_chunk_size))
        # Segment mode (default): translate numbered text segments as JSON and
        # rebuild the chapter by substitution — no HTML ever reaches the model.
        # Disable it to use the legacy raw-HTML chunk pipeline.
        self.segment_mode = bool(segment_mode)
        self.segment_max_chars = max(
            500,
            int(segment_max_chars or DEFAULT_SEGMENT_MAX_CHARS),
        )
        self.segment_max_segments = max(1, int(segment_max_segments))
        # 0/None → self.max_tries = 0 → unlimited retries (never give up on a
        # chunk); a positive value bounds structural failures only — an echo
        # or pinyin output still bypasses it (see _UntranslatedOutput).
        if max_tries is None:
            self.max_tries = DEFAULT_MAX_TRIES
        else:
            parsed_max_tries = int(max_tries)
            self.max_tries = parsed_max_tries if parsed_max_tries > 0 else DEFAULT_MAX_TRIES
        self.html_structure_min_similarity = min(
            1.0,
            max(0.0, float(html_structure_min_similarity)),
        )
        self.paragraph_completeness_ratio = min(
            1.0,
            max(0.0, float(paragraph_completeness_ratio)),
        )
        self._translation_cache: dict[str, str] = {}
        self._chapter_rules_cache: dict[str, str] = {}
        # Names already offered to the repair pass this run (never re-pay
        # for the same pinyin form on every chapter).
        self._name_repair_attempted: set[str] = set()
        # Raw model answer of the latest segment request (live monitor).
        self._last_segment_answer: str = ""

        consistency_config = consistency_config or {}
        self.consistency_enabled = bool(consistency_config.get("enabled", False))
        self.previous_translated_window = max(
            0, int(consistency_config.get("previous_translated_window", 0))
        )
        self.next_source_window = max(
            0, int(consistency_config.get("next_source_window", 0))
        )
        self.previous_context_max_chars = max(
            0, int(consistency_config.get("previous_context_max_chars", 2400))
        )
        self.next_source_max_chars = max(
            0, int(consistency_config.get("next_source_max_chars", 2400))
        )
        self.analysis_max_chars = max(
            1000, int(consistency_config.get("analysis_max_chars", 18000))
        )
        self.rules_max_chars = max(
            200, int(consistency_config.get("rules_max_chars", 1200))
        )
        # <CHAPTER_RULES> budget: the accumulated dictionary grows with every
        # chapter (78k+ characters on a long book) — cap it and, when a
        # chapter's own analysis says who is in it, render only those.
        self.rules_prompt_max_chars = max(
            200, int(consistency_config.get("rules_prompt_max_chars", 12000))
        )
        self.rules_filter_by_chapter = bool(
            consistency_config.get("rules_filter_by_chapter", True)
        )
        # Name glossary block (Chinese -> Vietnamese) prepended to
        # <CHAPTER_RULES>; its slice is reserved inside the rules budget so a
        # chapter always knows how its names are spelled.
        self.glossary_prompt_max_chars = max(
            200, int(consistency_config.get("glossary_prompt_max_chars", 2500))
        )
        # Pinyin leaked into the output is treated like untranslated source:
        # reject the chunk and retry — first with the known correction, and,
        # when the engine supports it, repairing the glossary on the way.
        self.pinyin_check = bool(consistency_config.get("pinyin_check", True))
        # Word-by-word Hán-Việt calque output is rejected and retried the
        # same way as an echo; set translation.consistency.calque_check to
        # false to accept whatever the model returns.
        self.calque_check = bool(consistency_config.get("calque_check", True))
        self.repair_pinyin_names = bool(
            consistency_config.get("repair_pinyin_names", True)
        )
        self.cache_chapter_rules = bool(consistency_config.get("cache_chapter_rules", True))

        # Global cross-chapter rules manager (persists character dictionary
        # and addressing rules across the entire book).
        self.global_rules: GlobalRulesManager | None = None
        if global_rules_path:
            self.global_rules = GlobalRulesManager(global_rules_path)
            self.global_rules.load()

        self.stats = {
            "chapters_processed": 0,
            "chunks_total": 0,
            "chunks_translated": 0,
            "cache_hits": 0,
            "fallback_split_events": 0,
            "fallback_generated_parts": 0,
            "echo_split_events": 0,
            "batch_submitted": 0,
            "batch_results": 0,
            "failed_chunks": 0,
            "manual_review_skips": 0,
            "segments_total": 0,
            "segments_translated": 0,
            "segment_groups": 0,
            "segment_map_errors": 0,
            "segment_handoffs": 0,
            "source_chars": 0,
            "translated_chars": 0,
            "api_calls": 0,
            "api_time_total_ms": 0.0,
            "api_time_last_ms": 0.0,
            "current_chunk": None,
        }

    def translate_html(
        self,
        soup,
        chapter_number: int | None = None,
        chapter_file_name: str | None = None,
        chapter_title: str | None = None,
        progress_callback: Callable[[int, int, int | None], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ):
        content = extract_html_content(soup, self.split_tag)
        effective_split_tag = self.split_tag
        br_count = content.count("<br>")
        p_close_count = content.count("</p>")

        # Re-evaluate split tag per chapter. A global split tag chosen from an
        # earlier chapter can create tiny + massive chunk pairs on chapters
        # with different markup density.
        if p_close_count > 0 and br_count > 0:
            effective_split_tag = "</p>" if p_close_count >= br_count else "<br>"

        if effective_split_tag not in content:
            alternate_split_tag = "</p>" if effective_split_tag == "<br>" else "<br>"
            if alternate_split_tag in content:
                logging.info(
                    "Adjusted split_tag for chapter from %s to %s",
                    effective_split_tag,
                    alternate_split_tag,
                )
                effective_split_tag = alternate_split_tag

        if self.segment_mode:
            return self._translate_html_segments(
                content,
                effective_split_tag=effective_split_tag,
                chapter_number=chapter_number,
                chapter_file_name=chapter_file_name,
                chapter_title=chapter_title,
                progress_callback=progress_callback,
                should_stop=should_stop,
            )

        chunk_records = split_html_with_metadata(content, effective_split_tag)
        chunks = [record["text"] for record in chunk_records]
        logging.info(f"Chapter split into {len(chunks)} chunks (before fallback split)")
        self.stats["chapters_processed"] += 1
        self.stats["chunks_total"] += len(chunks)
        chapter_rules = (
            self._analyze_chapter_consistency(content, chapter_number)
            if self.consistency_enabled
            else ""
        )
        if chapter_rules:
            log_consistency_event("CHAPTER_RULES_READY", f"{len(chapter_rules)} chars")

        translated: list[str] = []

        for index, chunk in tqdm(
            enumerate(chunks),
            desc="Translating chunks",
            leave=False,
            total=len(chunks),
        ):
            if should_stop and should_stop():
                raise _TranslationStopped
            if not chunk.strip():
                translated.append(chunk)
                continue

            previous_context = self._collect_previous_translated(translated, index)
            next_source_context = self._collect_next_source(chunks, index)
            cache_key = self._build_cache_key(
                chunk=chunk,
                chapter_rules=chapter_rules,
                previous_translated=previous_context,
                next_source=next_source_context,
            )

            cached_result = self._translation_cache.get(cache_key)
            if cached_result is not None:
                self.stats["cache_hits"] += 1
                translated.append(cached_result)
                self.stats["current_chunk"] = {
                    "chapter": chapter_number,
                    "index": index + 1,
                    "total": len(chunks),
                    "source": chunk,
                    "translated": cached_result,
                    "api_ms": None,
                }
                if progress_callback is not None:
                    progress_callback(index + 1, len(chunks), chapter_number)
                continue

            translated_chunk = self._translate_chunk(
                chunk,
                chapter_rules=chapter_rules,
                previous_translated=previous_context,
                next_source=next_source_context,
                chunk_index=index + 1,
                total_chunks=len(chunks),
                chunk_path=str(index + 1),
                chapter_number=chapter_number,
                chapter_file_name=chapter_file_name,
                chapter_title=chapter_title,
                should_stop=should_stop,
                progress_callback=progress_callback,
            )
            self._translation_cache[cache_key] = translated_chunk
            translated.append(translated_chunk)
            if progress_callback is not None:
                progress_callback(index + 1, len(chunks), chapter_number)

        if self.illustration_manager and self.illustration_manager.is_enabled():
            translated = self.illustration_manager.inject_illustrations(
                translated_chunks=translated,
                source_chunks=chunks,
                split_tag=effective_split_tag,
                chapter_number=chapter_number,
                chapter_file_name=chapter_file_name,
                chapter_title=chapter_title,
            )

        return assemble_html(translated, effective_split_tag)

    def translate_book_html_batch(
        self,
        soups: list,
        chapter_numbers: list | None = None,
        chapter_file_names: list | None = None,
        chapter_titles: list | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> list[str]:
        if not self.engine.supports_batch():
            raise RuntimeError("Current engine does not support batch translation")

        n = len(soups)
        chapter_numbers = chapter_numbers or [None] * n
        chapter_file_names = chapter_file_names or [None] * n
        chapter_titles = chapter_titles or [None] * n

        if self.segment_mode:
            # Segment requests are per-batch JSON calls, so there is nothing to
            # upload to the provider's batch endpoint: translate sequentially
            # (the id/guard retries need the answers inline anyway).
            logging.info(
                "Segment mode: %d chapters translated sequentially instead of "
                "through the batch API",
                n,
            )
            return [
                self.translate_html(
                    soup,
                    chapter_number=chapter_number,
                    chapter_file_name=chapter_file_name,
                    chapter_title=chapter_title,
                    should_stop=should_stop,
                )
                for soup, chapter_number, chapter_file_name, chapter_title in zip(
                    soups, chapter_numbers, chapter_file_names, chapter_titles
                )
            ]

        # Per-chapter state: list of (translatable, chunk_text, split_tag, cache_key)
        chapter_entries: list[list[tuple[bool, str, str, str | None]]] = []
        queued_texts: list[str] = []
        queued_text_set: set[str] = set()
        # cache_key -> chunk text (needed to map batch results back to keys)
        chunk_text_for_key: dict[str, str] = {}

        for soup, chapter_number, chapter_file_name, chapter_title in zip(
            soups, chapter_numbers, chapter_file_names, chapter_titles
        ):
            if should_stop and should_stop():
                raise _TranslationStopped
            content = extract_html_content(soup, self.split_tag)

            # Per-chapter split-tag re-evaluation (same logic as translate_html).
            effective_split_tag = self.split_tag
            br_count = content.count("<br>")
            p_close_count = content.count("</p>")
            if p_close_count > 0 and br_count > 0:
                effective_split_tag = "</p>" if p_close_count >= br_count else "<br>"
            if effective_split_tag not in content:
                alternate_split_tag = "</p>" if effective_split_tag == "<br>" else "<br>"
                if alternate_split_tag in content:
                    effective_split_tag = alternate_split_tag

            chunks = split_html(content, effective_split_tag)
            chapter_entries.append([])
            self.stats["chapters_processed"] += 1
            self.stats["chunks_total"] += len(chunks)

            chapter_rules = (
                self._analyze_chapter_consistency(content, chapter_number)
                if self.consistency_enabled
                else ""
            )
            if chapter_rules:
                log_consistency_event("CHAPTER_RULES_READY", f"{len(chapter_rules)} chars")

            for chunk_index, chunk in enumerate(chunks):
                if not chunk.strip() or self._is_tag_only_chunk(chunk):
                    # keep original text, not translatable
                    chapter_entries[-1].append((False, chunk, effective_split_tag, None))
                    continue

                next_source = (
                    self._collect_next_source(chunks, chunk_index)
                    if self.consistency_enabled
                    else []
                )
                cache_key = self._build_cache_key(chunk, chapter_rules, [], next_source)
                if cache_key in self._translation_cache:
                    chapter_entries[-1].append(
                        (True, chunk, effective_split_tag, cache_key)
                    )
                    continue
                if cache_key not in chunk_text_for_key:
                    chunk_text_for_key[cache_key] = chunk
                    if chunk not in queued_text_set:
                        queued_text_set.add(chunk)
                        queued_texts.append(chunk)
                chapter_entries[-1].append((True, chunk, effective_split_tag, cache_key))

        if queued_texts:
            logging.info(f"Submitting {len(queued_texts)} unique chunks to batch API")
            self.stats["batch_submitted"] += len(queued_texts)
            batch_results = self.engine.translate_batch(queued_texts)

            if len(batch_results) != len(queued_texts):
                raise RuntimeError("Batch result size does not match request size")

            for source, translated in zip(queued_texts, batch_results):
                self.stats["batch_results"] += 1
                self.stats["chunks_translated"] += 1
                self.stats["source_chars"] += len(source)
                self.stats["translated_chars"] += len(translated or "")
                # Store the result under every cache key that maps to this text.
                for key, text in chunk_text_for_key.items():
                    if text == source:
                        self._translation_cache[key] = translated

        translated_chapters: list[str] = []
        for chapter_offset, entries in enumerate(chapter_entries, start=1):
            translated: list[str] = []
            split_tag = self.split_tag
            for translatable, chunk, effective_split_tag, cache_key in entries:
                split_tag = effective_split_tag
                if not translatable:
                    translated.append(chunk)
                    continue

                cached_result = self._translation_cache.get(cache_key)
                if cached_result is None:
                    cached_result = self._translate_chunk(
                        chunk,
                        chapter_rules="",
                        chapter_number=chapter_offset,
                        chapter_file_name=chapter_file_names[chapter_offset - 1],
                        chapter_title=chapter_titles[chapter_offset - 1],
                    )
                    self._translation_cache[cache_key] = cached_result
                else:
                    self.stats["cache_hits"] += 1

                translated.append(cached_result)

            if self.illustration_manager and self.illustration_manager.is_enabled():
                translated = self.illustration_manager.inject_illustrations(
                    translated_chunks=translated,
                    source_chunks=[c for _, c, _, _ in entries],
                    split_tag=split_tag,
                    chapter_number=chapter_offset,
                    chapter_file_name=chapter_file_names[chapter_offset - 1],
                    chapter_title=chapter_titles[chapter_offset - 1],
                )

            translated_chapters.append(assemble_html(translated, split_tag))

        return translated_chapters

    # ------------------------------------------------------------------
    # Segment mode: numbered text segments in JSON, HTML rebuilt by
    # substitution (see translator/segmenter.py).
    # ------------------------------------------------------------------

    def _translate_html_segments(
        self,
        content: str,
        *,
        effective_split_tag: str,
        chapter_number: int | None = None,
        chapter_file_name: str | None = None,
        chapter_title: str | None = None,
        progress_callback: Callable[[int, int, int | None], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> str:
        """Translate a chapter through numbered text segments.

        Nothing but plain text leaves this method for the model: the markup is
        kept here as an ordered list of pieces, so no translation answer can
        break the HTML.  Every missing/extra/duplicate id is reported before
        the chapter is rebuilt.
        """
        segmented = segment_html(content)
        segments = segmented.translatable
        self.stats["chapters_processed"] += 1
        self.stats["segments_total"] += len(segments)

        chapter_rules = (
            self._analyze_chapter_consistency(content, chapter_number)
            if self.consistency_enabled
            else ""
        )
        if chapter_rules:
            log_consistency_event("CHAPTER_RULES_READY", f"{len(chapter_rules)} chars")

        groups = build_requests(
            segments,
            max_chars=self.segment_max_chars,
            max_segments=self.segment_max_segments,
        )
        self.stats["chunks_total"] += len(groups)
        self.stats["segment_groups"] += len(groups)
        logging.info(
            "Chapter %s: %s text segments (%s translatable) in %s requests",
            chapter_number,
            len(segmented.segments),
            len(segments),
            len(groups),
        )

        payloads = [build_payload(group) for group in groups]
        translated: dict[int, str] = {}
        translated_groups: list[str] = []

        status_rank = {"ok": 0, "retry": 1, "failed": 2}
        worst: dict[int, str] = {}

        def publish(
            index: int,
            values: dict[int, str],
            *,
            status: str,
            attempt: int | None = None,
            error: str | None = None,
            answer: str | None = None,
        ) -> None:
            """Expose what this request did to the live monitor.

            The monitor diffs ``source`` against ``translated``, so it must see
            the real markup (tags, koboSpan ids), not the JSON payload.  The
            worst status seen for a request sticks (a retry stays visible even
            once the group finishes cleanly).
            """
            if status_rank.get(status, 0) >= status_rank.get(worst.get(index, "ok"), 0):
                worst[index] = status
            source_html, translated_html = segmented.region_between(
                list(values), values
            )
            self.stats["current_chunk"] = {
                "chapter": chapter_number,
                "index": index + 1,
                "total": len(groups),
                "source": _clip_monitor_text(source_html),
                "translated": _clip_monitor_text(translated_html),
                # What the model actually receives for this request: numbered
                # text, never markup. Shown in the monitor so "is HTML being
                # sent?" is answerable without reading the code.
                "payload": _clip_monitor_text(payloads[index]),
                # Raw model answer for the latest attempt of this request.
                "answer": _clip_monitor_text(answer or self._last_segment_answer),
                "api_ms": self.stats["api_time_last_ms"] or None,
                "status": worst.get(index, status),
                "attempt": attempt,
                "error": error,
            }
            if progress_callback is not None:
                progress_callback(index + 1, len(groups), chapter_number)

        for index, group in enumerate(groups):
            if should_stop and should_stop():
                raise _TranslationStopped

            previous_context = self._collect_previous_translated(
                translated_groups, index
            )
            next_source_context = self._collect_next_source(payloads, index)
            cache_key = "segments::" + self._build_cache_key(
                chunk=payloads[index],
                chapter_rules=chapter_rules,
                previous_translated=previous_context,
                next_source=next_source_context,
            )

            cached = self._translation_cache.get(cache_key)
            if cached is not None:
                self.stats["cache_hits"] += 1
                group_result = {
                    int(key): value for key, value in json.loads(cached).items()
                }
            else:
                group_result = self._translate_segment_group(
                    group,
                    chapter_rules=chapter_rules,
                    previous_translated=previous_context,
                    next_source=next_source_context,
                    chunk_index=index + 1,
                    total_chunks=len(groups),
                    chapter_number=chapter_number,
                    chapter_file_name=chapter_file_name,
                    chapter_title=chapter_title,
                    should_stop=should_stop,
                    publish=lambda values, status, attempt, error, answer=None: publish(
                        index,
                        values,
                        status=status,
                        attempt=attempt,
                        error=error,
                        answer=answer,
                    ),
                )
                self._translation_cache[cache_key] = json.dumps(
                    group_result, ensure_ascii=False
                )

            translated.update(group_result)
            translated_groups.append(
                "\n".join(group_result[seg_id] for seg_id in sorted(group_result))
            )
            self.stats["segments_translated"] += len(group_result)
            self.stats["chunks_translated"] += 1
            self.stats["source_chars"] += sum(len(seg.core) for seg in group)
            self.stats["translated_chars"] += len(translated_groups[-1])
            if cached is not None:
                publish(
                    index,
                    {seg_id: translated[seg_id] for seg_id in sorted(group_result)},
                    status="ok",
                )

        self._log_chapter_calque_check(content, translated, chapter_number)

        if self.illustration_manager and self.illustration_manager.is_enabled():
            logging.warning(
                "Illustration injection is skipped in segment mode "
                "(set translation.segment_translation.enabled: false to use it)"
            )

        chapter_html = segmented.assemble(translated)
        return assemble_html([chapter_html], effective_split_tag)

    def _translate_segment_group(
        self,
        group: list[Segment],
        *,
        chapter_rules: str,
        previous_translated: list[str] | None,
        next_source: list[str] | None,
        chunk_index: int | None,
        total_chunks: int | None,
        chapter_number: int | None,
        chapter_file_name: str | None,
        chapter_title: str | None,
        should_stop: Callable[[], bool] | None,
        split_depth: int = 0,
        publish: Callable[..., None] | None = None,
    ) -> dict[int, str]:
        """Translate one request worth of segments, retrying only bad ids."""
        sources = {segment.id: segment for segment in group}
        results: dict[int, str] = {}
        pending = [segment.id for segment in group]
        attempts_by_id: dict[int, int] = {}
        corrections: dict[str, str] = {}
        calque_hits: list[str] = []
        reason = "map"
        map_failures = 0
        handed_off = False
        attempt = 1

        while pending:
            if should_stop and should_stop():
                raise _TranslationStopped

            # A segment that keeps failing (either its id is never mapped or
            # its text is rejected) is handed to the chunk pipeline, which owns
            # the whitelist/repair policy and can never loop forever.
            stubborn = [
                seg_id
                for seg_id in pending
                if attempts_by_id.get(seg_id, 0) >= SEGMENT_HANDOFF_AFTER
            ]
            if stubborn:
                for seg_id in stubborn:
                    self.stats["segment_handoffs"] += 1
                    logging.warning(
                        "Segment %s given to the chunk pipeline after %s rejections",
                        seg_id,
                        attempts_by_id.get(seg_id),
                    )
                    handed_off = True
                    results[seg_id] = self._translate_chunk(
                        sources[seg_id].core,
                        chapter_rules=chapter_rules,
                        chunk_index=chunk_index,
                        total_chunks=total_chunks,
                        chunk_path=f"{chunk_index}.{seg_id}",
                        chapter_number=chapter_number,
                        chapter_file_name=chapter_file_name,
                        chapter_title=chapter_title,
                        should_stop=should_stop,
                    )
                pending = [seg_id for seg_id in pending if seg_id not in results]
                continue

            payload = build_payload([sources[seg_id] for seg_id in pending])
            prepared = self.engine.build_contextual_input(
                current_chunk=payload,
                chapter_rules=chapter_rules,
                previous_translated=previous_translated,
                next_source=next_source,
                chunk_index=chunk_index,
                total_chunks=total_chunks,
            )
            if attempt == 1:
                text_to_translate = prepared
            else:
                text_to_translate = self._build_segment_retry_input(
                    prepared,
                    reason=reason,
                    to_lang=getattr(self.engine, "to_lang", "") or "",
                    corrections=corrections,
                    hits=calque_hits,
                )

            log_text("INPUT_CHUNK", payload)
            if text_to_translate != payload:
                log_text("INPUT_CHUNK_WITH_CONTEXT", text_to_translate)

            before = len(results)
            mapped: dict[int, str] = {}
            map_error: SegmentMapError | None = None
            try:
                mapped = self._request_segments(text_to_translate, pending)
            except SegmentMapError as error:
                map_error = error
                mapped = dict(error.partial)
                self.stats["segment_map_errors"] += 1
                logging.warning(
                    "Segment batch %s/%s rejected (attempt %s): %s",
                    chunk_index,
                    total_chunks,
                    attempt,
                    error,
                )

            rejected: dict[int, str] = {}
            for seg_id, value in mapped.items():
                if seg_id not in sources or seg_id in results:
                    continue
                issue, names, hits = self._segment_issues(
                    sources[seg_id].core, value
                )
                if issue is None and seg_id == pending[-1] and _looks_truncated(
                    sources[seg_id].core, value
                ):
                    # The last line is where a max_tokens cut lands; the count
                    # is still right, so only this check can catch it.
                    logging.warning(
                        "Segment %s looks cut off (%s -> %s chars) — retrying",
                        seg_id,
                        len(sources[seg_id].core),
                        len(value),
                    )
                    issue = "truncated"
                if issue is None:
                    results[seg_id] = value
                    continue
                rejected[seg_id] = issue
                if issue == "pinyin" and names and self.global_rules is not None:
                    corrections = self.global_rules.pinyin_fixes(names)
                elif issue == "calque" and hits:
                    calque_hits = list(hits)

            # Raw answer of this attempt (set by _request_segments even when
            # the mapping was rejected, so the monitor can show what came back).
            answer = self._last_segment_answer
            pending = [seg_id for seg_id in pending if seg_id not in results]

            if rejected:
                issues = list(rejected.values())
                reason = max(set(issues), key=issues.count)
            elif map_error is not None:
                reason = "map"

            if publish is not None:
                reported = {
                    seg_id: results.get(seg_id, "")
                    for seg_id in sources
                    if seg_id in results
                }
                if not reported:              # nothing usable: show the payload
                    reported = {seg_id: sources[seg_id].core for seg_id in pending}
                if map_error is not None or rejected:
                    publish(
                        reported,
                        "retry",
                        attempt,
                        str(map_error) if map_error is not None else reason,
                        answer,
                    )
                else:
                    publish(reported, "ok", attempt, None, answer)

            if len(results) == before:
                # Nothing landed: either the ids are unrecoverable or the model
                # cannot produce this much JSON.  Halve the request (smaller
                # JSON is easier to get right) before escalating per segment.
                map_failures += 1
                if (
                    len(pending) > 1
                    and map_failures >= 2
                    and split_depth < SEGMENT_GROUP_MAX_SPLIT_DEPTH
                ):
                    middle = len(pending) // 2
                    logging.warning(
                        "Segment batch %s/%s split into %s + %s after %s failures",
                        chunk_index,
                        total_chunks,
                        middle,
                        len(pending) - middle,
                        map_failures,
                    )
                    for half in (pending[:middle], pending[middle:]):
                        results.update(
                            self._translate_segment_group(
                                [sources[seg_id] for seg_id in half],
                                chapter_rules=chapter_rules,
                                previous_translated=previous_translated,
                                next_source=next_source,
                                chunk_index=chunk_index,
                                total_chunks=total_chunks,
                                chapter_number=chapter_number,
                                chapter_file_name=chapter_file_name,
                                chapter_title=chapter_title,
                                should_stop=should_stop,
                                split_depth=split_depth + 1,
                                publish=publish,
                            )
                        )
                    pending = []
                    continue
                for seg_id in pending:
                    attempts_by_id[seg_id] = attempts_by_id.get(seg_id, 0) + 1
            else:
                map_failures = 0

            if should_stop and should_stop():
                raise _TranslationStopped
            attempt += 1

        if publish is not None and handed_off and results:
            publish(
                results,
                "failed",
                attempt,
                "segment fell back to the chunk pipeline",
            )
        return results

    def _request_segments(
        self,
        text_to_translate: str,
        expected_ids: list[int],
    ) -> dict[int, str]:
        """One segment request: send, time, and validate the id mapping."""
        setter = getattr(self.engine, "set_prompt_mode", None)
        previous_mode = setter("segments") if setter is not None else None
        started = time.perf_counter()
        try:
            output = self.engine.translate(text_to_translate)
        finally:
            if setter is not None:
                setter(previous_mode)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self.stats["api_calls"] += 1
        self.stats["api_time_total_ms"] += elapsed_ms
        self.stats["api_time_last_ms"] = elapsed_ms
        log_text("AI_RESPONSE", output or "")
        self._last_segment_answer = output or ""
        return parse_segment_output(output, expected_ids)

    def _segment_issues(
        self,
        source_text: str,
        output_text: str,
    ) -> tuple[str | None, list[str], list[str]]:
        """Guards applied to one translated segment -> (issue, names, calque)."""
        if HTML_TAG_PATTERN.search(output_text or ""):
            logging.warning("Segment output contains HTML: %.200s", output_text)
            return "structure", [], []
        if self._has_untranslated_content(source_text, output_text):
            return "untranslated", [], []
        names = self._detect_pinyin_names(source_text, output_text)
        if names:
            return "pinyin", names, []
        hits = self._detect_hanviet_calque(source_text, output_text)
        if hits:
            return "calque", [], hits
        return None, [], []

    @staticmethod
    def _build_segment_retry_input(
        text: str,
        reason: str = "map",
        to_lang: str = "",
        corrections: dict[str, str] | None = None,
        hits: list[str] | None = None,
    ) -> str:
        lang = to_lang or "the target language"
        contract = (
            "Reply in the SAME numbered format: one line per number, same digits,\n"
            "e.g. `**7** bản dịch`. Nothing before or after the list.\n"
            "- exactly the numbers of the input below, each exactly once;\n"
            "- the same number of lines as the input: no added, merged or\n"
            "  dropped numbers, no blank lines.\n"
        )
        if reason == "pinyin":
            correction_block = ""
            if corrections:
                correction_block = "NAME CORRECTIONS (mandatory):\n" + "".join(
                    f"  {bad} -> {good}\n" for bad, good in corrections.items()
                )
            head = (
                "Previous output REJECTED: person names were written as pinyin / "
                "romanized Chinese. Rewrite EVERY name in natural Vietnamese "
                "(Hán-Việt), e.g. Bai Qing Xia -> Bạch Thanh Hạ, and keep "
                "nicknames (Tiểu Hạ, Hạ Hạ) unchanged.\n"
                f"{correction_block}"
            )
        elif reason == "calque":
            found = ", ".join(hits or []) or "Sino-Việt grammar particles"
            head = (
                "Previous output REJECTED: it was a word-by-word Hán-Việt calque "
                f"(markers: {found}) — each Chinese character read as its sound "
                "with Chinese word order. That is not Vietnamese: translate "
                "grammar words (的=của/omit, 就=đã/liền, 我=tôi, 了=omit or "
                "xong/rồi, 和=và/với, 着=đang) and use natural Vietnamese "
                "word order. Hán-Việt readings are for proper nouns only.\n"
            )
        elif reason == "untranslated":
            head = (
                "Previous output REJECTED: it copied the source instead of "
                f"translating. Every \"text\" value must be {lang}, with no "
                "source-language sentence left in it.\n"
            )
        elif reason == "truncated":
            head = (
                "Previous output REJECTED: the last line stopped mid-sentence, "
                "so the answer was cut off. Translate every line completely.\n"
            )
        elif reason == "structure":
            head = (
                "Previous output REJECTED: a \"text\" value contained HTML or "
                "other markup. Output plain text only.\n"
            )
        else:
            head = (
                "Previous output REJECTED: it was not valid segment JSON, or its "
                "ids did not match the input (missing/extra/duplicate ids).\n"
            )
        return f"{head}CORRECTION REQUIRED:\n{contract}\nInput:\n{text}"

    def _log_chapter_calque_check(
        self,
        source_content: str,
        translated: dict[int, str],
        chapter_number: int | None,
    ) -> None:
        """Chapter-level safety net for the per-segment calque guard.

        Segments are short, so a few of them can each stay under the marker
        threshold while the chapter as a whole reads like a calque.  This is a
        report only (the offending ids were already retried individually).
        """
        if not self.calque_check or not translated:
            return
        joined = "\n".join(translated[seg_id] for seg_id in sorted(translated))
        hits = detect_hanviet_calque(source_content, joined)
        if hits:
            logging.warning(
                "Chapter %s still reads like a Hán-Việt calque after retries "
                "(markers: %s) — check the translation quality",
                chapter_number,
                ", ".join(hits),
            )

    def _translate_chunk(
        self,
        text: str,
        chapter_rules: str = "",
        previous_translated: list[str] | None = None,
        next_source: list[str] | None = None,
        chunk_index: int | None = None,
        total_chunks: int | None = None,
        chunk_path: str | None = None,
        chapter_number: int | None = None,
        chapter_file_name: str | None = None,
        chapter_title: str | None = None,
        should_stop: Callable[[], bool] | None = None,
        progress_callback: Callable[[int, int, int | None], None] | None = None,
        echo_split_depth: int = 0,
    ) -> str:
        if self._is_tag_only_chunk(text):
            logging.info("Skipping translation for tag-only chunk")
            log_text("AI_RESPONSE", text)
            self.stats["chunks_translated"] += 1
            self.stats["source_chars"] += len(text)
            self.stats["translated_chars"] += len(text)
            return text

        # Split oversized chunks before adding contextual wrappers so each request
        # stays bounded and context windows remain predictable.
        if len(text) > self.fallback_max_chunk_size:
            fallback_parts = self._split_oversized_chunk(
                text,
                max_size=self.fallback_max_chunk_size,
            )
            if len(fallback_parts) > 1:
                self.stats["fallback_split_events"] += 1
                self.stats["fallback_generated_parts"] += len(fallback_parts)
                logging.info(
                    f"Oversized chunk ({len(text)} chars) split into {len(fallback_parts)} fallback parts"
                )
                return self._translate_parts(
                    fallback_parts,
                    chapter_rules=chapter_rules,
                    chunk_path=chunk_path,
                    chapter_number=chapter_number,
                    chapter_file_name=chapter_file_name,
                    chapter_title=chapter_title,
                    should_stop=should_stop,
                    progress_callback=progress_callback,
                    echo_split_depth=echo_split_depth,
                )

        prepared_input = self.engine.build_contextual_input(
            current_chunk=text,
            chapter_rules=chapter_rules,
            previous_translated=previous_translated,
            next_source=next_source,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
        )

        log_text("INPUT_CHUNK", text)
        if prepared_input != text:
            log_text("INPUT_CHUNK_WITH_CONTEXT", prepared_input)

        attempt = 1
        specific_http500_abort_count = 0
        http500_manual_records = 0
        untranslated_streak = 0
        last_untranslated = False
        last_pinyin = False
        last_calque = False
        last_calque_hits: list[str] = []
        pinyin_corrections: dict[str, str] = {}
        pinyin_unknown_streak = 0
        pinyin_refusal_streak = 0
        pinyin_refusal_names: tuple[str, ...] | None = None
        result = None
        dt_ms = None
        last_error = None
        while True:
            if should_stop and should_stop():
                raise _TranslationStopped
            try:
                if attempt == 1:
                    text_to_translate = prepared_input
                else:
                    if last_pinyin:
                        reason = "pinyin"
                    elif last_calque:
                        reason = "calque"
                    elif last_untranslated:
                        reason = "untranslated"
                    else:
                        reason = "structure"
                    text_to_translate = self._build_retry_input(
                        prepared_input,
                        reason=reason,
                        to_lang=getattr(self.engine, "to_lang", "") or "",
                        corrections=pinyin_corrections if last_pinyin else None,
                        hits=last_calque_hits,
                    )
                last_untranslated = False
                last_pinyin = False
                last_calque = False
                if (
                    attempt == 1
                    and self.consistency_enabled
                    and hasattr(self.engine, "translate_with_context")
                ):
                    api_call = lambda: self.engine.translate_with_context(
                        text=text,
                        chapter_rules=chapter_rules,
                        previous_translated=previous_translated or [],
                        next_source=next_source or [],
                        chunk_index=chunk_index,
                        total_chunks=total_chunks,
                    )
                else:
                    api_call = lambda: self.engine.translate(text_to_translate)
                t0 = time.perf_counter()
                result = api_call()
                dt_ms = (time.perf_counter() - t0) * 1000.0
                self.stats["api_calls"] += 1
                self.stats["api_time_total_ms"] += dt_ms
                self.stats["api_time_last_ms"] = dt_ms
                result = self._normalize_model_output(result, text)
                result = _repair_wrapper_balance(text, result)

                if not (result or "").strip():
                    # An empty answer passes every structural guard when the
                    # source carries no tag (a single text segment), so it must
                    # be rejected explicitly or it would blank the chapter.
                    raise ValueError("Model output is empty")
                if self._is_html_tag_missing(text, result):
                    raise ValueError("Model output lost HTML tags")
                if self._has_paragraph_completeness_mismatch(text, result):
                    raise ValueError("Model output lost too many paragraphs")
                if self._has_html_structure_mismatch(text, result):
                    raise ValueError("Model output changed HTML structure")
                if self._has_untranslated_content(text, result):
                    raise _UntranslatedOutput(
                        "Model output left source text untranslated"
                    )
                pinyin_hits = self._detect_pinyin_names(text, result)
                if pinyin_hits:
                    raise _PinyinOutput(
                        "Model output used pinyin for names: "
                        + ", ".join(pinyin_hits),
                        pinyin_hits,
                    )
                calque_hits = self._detect_hanviet_calque(text, result)
                if calque_hits:
                    raise _CalqueOutput(
                        "Model output is a word-by-word Hán-Việt calque: "
                        + ", ".join(calque_hits),
                        calque_hits,
                    )

                log_text("AI_RESPONSE", result)
                self.stats["chunks_translated"] += 1
                self.stats["source_chars"] += len(text)
                self.stats["translated_chars"] += len(result or "")
                self.stats["current_chunk"] = {
                    "chapter": chapter_number,
                    "index": chunk_index,
                    "total": total_chunks,
                    "source": _clip_monitor_text(text),
                    "translated": _clip_monitor_text(result),
                    "payload": _clip_monitor_text(text_to_translate),
                    "answer": _clip_monitor_text(result),
                    "api_ms": dt_ms,
                }
                return result

            except Exception as e:
                # 0/None = unlimited, so the label says "inf" (the UI only
                # shows the attempt number, never a denominator).
                max_tries_label = "inf" if not self.max_tries else str(self.max_tries)
                logging.warning(
                    f"Chunk failed (attempt {attempt}/{max_tries_label}): {e}"
                )
                last_error = str(e)
                last_untranslated = isinstance(e, _UntranslatedOutput)
                last_pinyin = isinstance(e, _PinyinOutput)
                last_calque = isinstance(e, _CalqueOutput)
                last_calque_hits = list(e.hits) if last_calque else []
                if not last_pinyin:
                    pinyin_refusal_streak = 0
                    pinyin_refusal_names = None
                if last_pinyin and self.global_rules is not None:
                    # fresh look: the repair pass may have just learned it
                    pinyin_corrections = self.global_rules.pinyin_fixes(e.names)
                    unknown = [
                        name for name in e.names
                        if name not in pinyin_corrections
                    ]
                    if unknown:
                        pinyin_unknown_streak += 1
                        if (
                            pinyin_unknown_streak
                            >= PINYIN_UNKNOWN_AUTO_WHITELIST_AFTER
                        ):
                            for name in unknown:
                                self.global_rules.add_to_whitelist(name)
                            self.global_rules.save()
                            log_consistency_event(
                                "PINYIN_WHITELISTED",
                                ", ".join(unknown[:8]),
                            )
                            logging.warning(
                                "No known correction for pinyin names %s — "
                                "whitelisted after %d attempts",
                                unknown, pinyin_unknown_streak,
                            )
                    else:
                        pinyin_unknown_streak = 0
                        # Every name HAS a correction and the model still
                        # wrote the flagged form: count consecutive refusals
                        # of the SAME forms. Three in a row is not a
                        # translation slip — the glossary is wrong here.
                        same_names = (
                            tuple(sorted(e.names)) == pinyin_refusal_names
                        )
                        pinyin_refusal_names = tuple(sorted(e.names))
                        pinyin_refusal_streak = (
                            pinyin_refusal_streak + 1 if same_names else 1
                        )
                        if (
                            pinyin_refusal_streak
                            >= PINYIN_MAPPING_REFUSAL_AFTER
                            and e.names
                        ):
                            for name in e.names:
                                self.global_rules.remove_pinyin_mapping(name)
                                self.global_rules.add_to_whitelist(name)
                            self.global_rules.save()
                            log_consistency_event(
                                "PINYIN_MAPPING_REJECTED",
                                ", ".join(e.names[:8]),
                            )
                            logging.warning(
                                "Model refused the glossary correction for %s "
                                "%d times in a row — mapping dropped, form "
                                "whitelisted",
                                e.names, pinyin_refusal_streak,
                            )
                            pinyin_refusal_streak = 0
                            pinyin_refusal_names = None
                            # Retry as a plain translation pass: with the
                            # correction gone there is nothing to argue with.
                            last_pinyin = False
                            last_untranslated = False
                # Surface the failed attempt on the live monitor (so a structural
                # mismatch like a dropped koboSpan id is visible before give-up).
                self.stats["current_chunk"] = {
                    "chapter": chapter_number,
                    "index": chunk_index,
                    "total": total_chunks,
                    "source": text,
                    "translated": result if result is not None else "",
                    "api_ms": dt_ms,
                    "status": "retry",
                    "attempt": attempt,
                    "error": last_error,
                }
                if progress_callback is not None:
                    progress_callback(chunk_index, total_chunks, chapter_number)

                if last_untranslated:
                    # An echo must never slip into the output by exhausting the
                    # retry budget: keep retrying until it translates or the
                    # user stops the job. Record a manual-review task every Nth
                    # consecutive failure so stuck chunks stay visible instead
                    # of burning API calls silently.
                    untranslated_streak += 1
                    if (
                        untranslated_streak >= ECHO_SPLIT_AFTER_ATTEMPTS
                        and echo_split_depth < ECHO_SPLIT_MAX_DEPTH
                        and len(text) >= ECHO_SPLIT_MIN_CHARS * 2
                    ):
                        # Retry prompt/temperature variations do not break a
                        # copy loop, but a smaller request does — hand each
                        # half to its own retry loop (which may split again).
                        echo_parts = self._split_oversized_chunk(
                            text,
                            max_size=max(ECHO_SPLIT_MIN_CHARS, len(text) // 2),
                        )
                        if len(echo_parts) > 1:
                            logging.warning(
                                f"Chunk echoed the source {untranslated_streak} times "
                                f"({len(text)} chars) — splitting into {len(echo_parts)} "
                                "parts and retrying each"
                            )
                            self.stats["echo_split_events"] += 1
                            return self._translate_parts(
                                echo_parts,
                                chapter_rules=chapter_rules,
                                chunk_path=chunk_path,
                                chapter_number=chapter_number,
                                chapter_file_name=chapter_file_name,
                                chapter_title=chapter_title,
                                should_stop=should_stop,
                                progress_callback=progress_callback,
                                echo_split_depth=echo_split_depth,
                            )
                    if untranslated_streak % UNTRANSLATED_MANUAL_QUEUE_EVERY == 0:
                        self._record_manual_translation_task(
                            source_text=text,
                            prepared_prompt=prepared_input,
                            last_attempt_prompt=text_to_translate,
                            error_message=(
                                f"{last_error} "
                                f"({untranslated_streak} consecutive untranslated attempts; still retrying)"
                            ),
                            attempt=attempt,
                            chapter_number=chapter_number,
                            chapter_file_name=chapter_file_name,
                            chapter_title=chapter_title,
                            chunk_index=chunk_index,
                            total_chunks=total_chunks,
                            chunk_path=chunk_path,
                        )
                        logging.warning(
                            "Chunk still untranslated after %s attempts; "
                            "queued for manual review, keep retrying",
                            untranslated_streak,
                        )
                else:
                    untranslated_streak = 0

                if self._is_google_silent_abort_http500_error(e):
                    specific_http500_abort_count += 1
                    if specific_http500_abort_count >= 3:
                        # Never skip the chunk (that would write the source
                        # language into the output): surface it so a dead
                        # engine stays visible, then start a new group of 3
                        # and keep retrying.  Only the first few groups are
                        # appended to the review queue — a permanently broken
                        # engine must not grow that file without bound.
                        specific_http500_abort_count = 0
                        if http500_manual_records < HTTP500_MANUAL_RECORDS_PER_CHUNK:
                            http500_manual_records += 1
                            self.stats["manual_review_skips"] += 1
                            self._record_manual_translation_task(
                                source_text=text,
                                prepared_prompt=prepared_input,
                                last_attempt_prompt=text_to_translate,
                                error_message=str(e),
                                attempt=attempt,
                                chapter_number=chapter_number,
                                chapter_file_name=chapter_file_name,
                                chapter_title=chapter_title,
                                chunk_index=chunk_index,
                                total_chunks=total_chunks,
                                chunk_path=chunk_path,
                            )
                        logging.error(
                            "Repeated WebAI HTTP 500 silent-abort errors "
                            "(attempt %s) — keep retrying",
                            attempt,
                        )

                if (
                    not last_untranslated
                    and self.max_tries
                    and attempt >= self.max_tries
                ):
                    break

                if should_stop and should_stop():
                    raise _TranslationStopped

                sleep_seconds = min(
                    REQUEST_TIMEOUT * (BACKOFF_MULTIPLIER ** min(attempt - 1, 12)),
                    MAX_BACKOFF_SECONDS,
                )
                time.sleep(sleep_seconds)
                attempt += 1

        logging.error("Giving up on chunk, returning original")
        self.stats["failed_chunks"] += 1
        self.stats["current_chunk"] = {
            "chapter": chapter_number,
            "index": chunk_index,
            "total": total_chunks,
            "source": text,
            "translated": result if result is not None else "",
            "api_ms": None,
            "status": "failed",
            "attempt": attempt,
            "error": last_error or "exceeded max tries",
        }
        if progress_callback is not None:
            progress_callback(chunk_index, total_chunks, chapter_number)
        return text

    def _translate_parts(
        self,
        parts: list[str],
        *,
        chapter_rules: str,
        chunk_path: str | None,
        chapter_number: int | None,
        chapter_file_name: str | None,
        chapter_title: str | None,
        should_stop: Callable[[], bool] | None,
        progress_callback: Callable[[int, int, int | None], None] | None,
        echo_split_depth: int,
    ) -> str:
        """Translate each part of a split chunk and glue the results back.

        Parts keep the same context the single-chunk request had: the parts
        already translated feed the previous-translated window, the parts
        still ahead feed the next-source window.  ``should_stop`` is handed
        down so a stopped job aborts between parts instead of finishing a
        split it no longer wants.
        """
        translated_parts: list[str] = []
        for part_index, part in enumerate(parts, start=1):
            if self.consistency_enabled and self.previous_translated_window > 0:
                start = max(0, len(translated_parts) - self.previous_translated_window)
                part_previous = [
                    p for p in translated_parts[start:] if p.strip()
                ]
            else:
                part_previous = []

            part_next = [
                fb for fb in parts[part_index:part_index + self.next_source_window]
                if fb.strip()
            ]
            translated_parts.append(
                self._translate_chunk(
                    part,
                    chapter_rules=chapter_rules,
                    previous_translated=part_previous,
                    next_source=part_next,
                    chunk_index=part_index,
                    total_chunks=len(parts),
                    chunk_path=(
                        f"{chunk_path}.{part_index}"
                        if chunk_path
                        else str(part_index)
                    ),
                    chapter_number=chapter_number,
                    chapter_file_name=chapter_file_name,
                    chapter_title=chapter_title,
                    should_stop=should_stop,
                    progress_callback=progress_callback,
                    echo_split_depth=echo_split_depth + 1,
                )
            )
        merged = "".join(translated_parts)
        log_text("AI_RESPONSE", merged)
        self.stats["chunks_translated"] += 1
        self.stats["source_chars"] += sum(len(part) for part in parts)
        self.stats["translated_chars"] += len(merged or "")
        return merged

    @staticmethod
    def _is_google_silent_abort_http500_error(error: Exception) -> bool:
        message = str(error).lower()
        if "http 500" not in message:
            return False
        return "silently aborted by google" in message

    def _record_manual_translation_task(
        self,
        source_text: str,
        prepared_prompt: str,
        last_attempt_prompt: str,
        error_message: str,
        attempt: int,
        chapter_number: int | None,
        chapter_file_name: str | None,
        chapter_title: str | None,
        chunk_index: int | None,
        total_chunks: int | None,
        chunk_path: str | None,
    ) -> None:
        payload = {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "error": error_message,
            "attempt": attempt,
            "source_text": source_text,
            "prompt": prepared_prompt,
            "last_attempt_prompt": last_attempt_prompt,
            "ebook_position": {
                "chapter_number": chapter_number,
                "chapter_file_name": chapter_file_name,
                "chapter_title": chapter_title,
                "chunk_index": chunk_index,
                "total_chunks": total_chunks,
                "chunk_path": chunk_path,
            },
        }

        review_file = os.path.abspath(DEFAULT_MANUAL_REVIEW_FILE)
        with open(review_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False))
            f.write("\n")

        logging.warning("Manual review task appended to %s", review_file)

    def get_stats(self) -> dict:
        s = dict(self.stats)
        calls = s.get("api_calls", 0)
        s["api_time_avg_ms"] = (s.get("api_time_total_ms", 0.0) / calls) if calls else 0.0
        return s

    def _analyze_chapter_consistency(
        self, content: str, chapter_number: int | None = None
    ) -> str:
        """Analyze chapter for addressing rules and merge into global state.

        Returns the prompt text to inject for this chapter: the characters
        its own analysis found, inside ``rules_prompt_max_chars``.  A stored
        analysis whose content hash matches skips the analysis LLM call.
        """
        if not self.consistency_enabled:
            return ""

        chapter_hash = hashlib.sha1(content.encode("utf-8", errors="ignore")).hexdigest()

        if not hasattr(self.engine, "analyze_chapter_consistency"):
            log_consistency_event("SKIP_ANALYSIS", "Engine does not support chapter analysis")
            return self._render_chapter_rules(chapter_number, content)

        # Same chapter text analysed before → reuse it, no LLM call needed.
        if self.global_rules and self.global_rules.has_analysis(chapter_number, chapter_hash):
            stored = self.global_rules.get_analysis(chapter_number)
            log_consistency_event(
                "ANALYSIS_REUSED",
                f"chapter={chapter_number} hash={chapter_hash[:12]}",
            )
            if self.cache_chapter_rules:
                self._chapter_rules_cache[chapter_hash] = stored
            return self._render_chapter_rules(chapter_number, content)

        if self.cache_chapter_rules and chapter_hash in self._chapter_rules_cache:
            log_consistency_event("RULES_CACHE_HIT", chapter_hash[:12])
            cached = self._chapter_rules_cache[chapter_hash]
            if cached and self.global_rules and self.global_rules.get_analysis(
                chapter_number
            ) != cached:
                self.global_rules.merge_from_analysis(
                    cached, chapter_number, content_hash=chapter_hash
                )
                self.global_rules.save()
            return self._render_chapter_rules(chapter_number, content)

        # Build context: include existing global rules so the LLM knows
        # what has already been established for prior chapters — budgeted,
        # the full dictionary can dwarf the chapter excerpt itself.  The
        # name glossary goes first so new chapters reuse established
        # spellings instead of inventing another reading.
        existing_context = ""
        if self.global_rules and self.global_rules.character_count > 0:
            glossary_context = self.global_rules.glossary_text(
                content, budget=self.glossary_prompt_max_chars
            )
            rules_context = self.global_rules.to_prompt_text(
                budget=max(
                    200, self.rules_prompt_max_chars - len(glossary_context)
                )
            )
            existing_context = (
                ("\n\n" + glossary_context) if glossary_context else ""
            ) + (
                "\n\nEXISTING GLOBAL RULES (from previous chapters — "
                "keep these and only ADD new information):\n"
                + rules_context
            )

        excerpt = self._analysis_excerpt(content)
        try:
            rules = self.engine.analyze_chapter_consistency(
                excerpt + existing_context
            ) or ""
            rules = rules.strip()
            if len(rules) > self.rules_max_chars:
                rules = rules[: self.rules_max_chars].rstrip()
            if rules:
                log_text("CHAPTER_RULES", rules)
                if self.cache_chapter_rules:
                    self._chapter_rules_cache[chapter_hash] = rules

                # Merge into global rules (cross-chapter memory)
                if self.global_rules:
                    self.global_rules.merge_from_analysis(
                        rules, chapter_number, content_hash=chapter_hash
                    )
                    self.global_rules.save()
                    log_consistency_event(
                        "GLOBAL_RULES_MERGED",
                        f"chapter={chapter_number} chars={self.global_rules.character_count}",
                    )
                    # Names the analysis produced that we refuse to memorise
                    # (pinyin/Chinese with no mapping) get one repair call.
                    self._maybe_repair_pending_names(excerpt)
            # Same render on every path (fresh, cached, failed) so the prompt
            # and the translation cache key stay identical across runs.
            return self._render_chapter_rules(chapter_number, content)
        except Exception as error:
            logging.warning(f"Chapter analysis failed, fallback to normal translation: {error}")
            log_consistency_event("ANALYSIS_FAILED", str(error))
            return self._render_chapter_rules(chapter_number, content)

    def _maybe_repair_pending_names(self, excerpt: str) -> dict[str, str]:
        """Ask the engine to turn unknown Chinese/pinyin names into
        ``Chinese=Vietnamese`` glossary pairs — once per name per run.

        Returns the corrections that are applicable to a retry prompt."""
        if not self.repair_pinyin_names or not self.global_rules:
            return {}
        if not hasattr(self.engine, "repair_names"):
            return {}
        todo = [
            name for name in self.global_rules.pending
            if name and name not in self._name_repair_attempted
        ]
        if not todo:
            return {}
        self._name_repair_attempted.update(todo)
        try:
            reply = self.engine.repair_names(todo[:12], excerpt) or ""
        except Exception as error:
            logging.warning("Name repair failed: %s", error)
            log_consistency_event("NAME_REPAIR_FAILED", str(error))
            return {}
        if not reply.strip():
            return {}
        fixes = self.global_rules.apply_repair(reply)
        self.global_rules.save()
        log_consistency_event(
            "NAME_REPAIR",
            f"asked={min(len(todo), 12)} fixes={len(fixes)} "
            f"whitelist={len(self.global_rules.whitelist)}",
        )
        return fixes

    def _analysis_excerpt(self, content: str) -> str:
        """Chapter text for the rules analysis — never markup in segment mode.

        The consistency call is the one request that still receives a slice of
        the chapter, and in segment mode the promise is that the model sees no
        HTML at all.  Tags become line breaks so paragraphs stay separated.
        """
        budget = self.analysis_max_chars
        if not self.segment_mode:
            return content[:budget]
        text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", content,
                      flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"<[^>]+>", "\n", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if len(text) > budget:
            cut = text.rfind("\n", 0, budget)
            text = text[: cut if cut > budget // 2 else budget]
        return text

    def _render_chapter_rules(
        self,
        chapter_number: int | None = None,
        source_text: str | None = None,
    ) -> str:
        """<CHAPTER_RULES> text for one chapter.

        Opens with the name glossary (only the Chinese forms this chapter's
        source actually uses), then the characters its own analysis named
        (rules about anyone else are noise for this chapter), all capped at
        ``rules_prompt_max_chars``; with no analysis available the budgeted
        full dictionary is used so a chapter is never left without rules.
        """
        if not self.global_rules:
            return ""

        only = None
        if self.rules_filter_by_chapter and chapter_number is not None:
            analysis = self.global_rules.get_analysis(chapter_number)
            if analysis:
                only = self.global_rules.chars_in_analysis(analysis) or None

        glossary = self.global_rules.glossary_text(
            source_text or "", budget=self.glossary_prompt_max_chars
        )
        glossary_block = f"{glossary}\n" if glossary else ""
        remaining = max(0, self.rules_prompt_max_chars - len(glossary_block))
        text = self.global_rules.to_prompt_text(only=only, budget=remaining)
        combined = f"{glossary_block}{text}".strip()

        if combined and only:
            log_consistency_event(
                "RULES_PROMPT",
                f"chapter={chapter_number} chars={len(combined)} scoped=yes "
                f"glossary={len(glossary_block)} "
                f"global={len(self.global_rules.to_prompt_text())}",
            )
        elif combined:
            log_consistency_event(
                "RULES_PROMPT",
                f"chapter={chapter_number} chars={len(combined)} scoped=no "
                f"glossary={len(glossary_block)}",
            )
        return combined

    def _collect_previous_translated(self, translated: list[str], index: int) -> list[str]:
        if not self.consistency_enabled or self.previous_translated_window <= 0:
            return []

        start = max(0, index - self.previous_translated_window)
        selected = [chunk for chunk in translated[start:index] if chunk.strip()]
        return self._limit_context_chunks(
            selected,
            max_chars=self.previous_context_max_chars,
            keep_recent_tail=True,
        )

    def _collect_next_source(self, chunks: list[str], index: int) -> list[str]:
        if not self.consistency_enabled or self.next_source_window <= 0:
            return []

        end = min(len(chunks), index + 1 + self.next_source_window)
        selected = [chunk for chunk in chunks[index + 1:end] if chunk.strip()]
        return self._limit_context_chunks(
            selected,
            max_chars=self.next_source_max_chars,
            keep_recent_tail=False,
        )

    @staticmethod
    def _limit_context_chunks(
        chunks: list[str],
        max_chars: int,
        keep_recent_tail: bool,
    ) -> list[str]:
        if max_chars <= 0 or not chunks:
            return []

        ordered = list(reversed(chunks)) if keep_recent_tail else list(chunks)
        kept: list[str] = []
        consumed = 0

        for chunk in ordered:
            text = (chunk or "").strip()
            if not text:
                continue

            remaining = max_chars - consumed
            if remaining <= 0:
                break

            if len(text) <= remaining:
                kept.append(text)
                consumed += len(text)
                continue

            # Keep a useful tail for previous context and a useful head for next
            # context so the model still sees nearby dialogue cues.
            if remaining >= 200:
                clipped = text[-remaining:] if keep_recent_tail else text[:remaining]
                kept.append(clipped)
            break

        if keep_recent_tail:
            kept.reverse()
        return kept

    def _build_cache_key(
        self,
        chunk: str,
        chapter_rules: str,
        previous_translated: list[str],
        next_source: list[str],
    ) -> str:
        if not self.consistency_enabled:
            return chunk

        payload = "\n\n".join(
            [
                chunk,
                chapter_rules,
                "\n".join(previous_translated),
                "\n".join(next_source),
            ]
        )
        digest = hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()
        return f"ctx::{digest}"

    @staticmethod
    def _build_retry_input(
        text: str,
        reason: str = "structure",
        to_lang: str = "",
        corrections: dict[str, str] | None = None,
        hits: list[str] | None = None,
    ) -> str:
        if reason == "pinyin":
            lang = to_lang or "the target language"
            correction_block = ""
            if corrections:
                correction_block = "NAME CORRECTIONS (mandatory):\n" + "".join(
                    f"  {bad} -> {good}\n" for bad, good in corrections.items()
                )
            retry_prefix = (
                "Previous output REJECTED: person names were written as pinyin "
                "/ romanized Chinese, which is forbidden. "
                f"{correction_block}"
                "Rewrite EVERY person name in natural Vietnamese (Hán-Việt "
                "reading) — for example Bai Qing Xia must become Bạch Thanh Hạ. "
                "Keep nicknames (Tiểu Hạ, Hạ Hạ, Thu Thu) exactly as they are. "
                f"Translate only visible text nodes into {lang} and keep all "
                "HTML tags, attributes, entities, URLs, and code-like tokens "
                "unchanged. Output translated content only with original HTML "
                "preserved.\n\n"
                "Input:\n"
            )
            return f"{retry_prefix}{text}"
        if reason == "untranslated":
            lang = to_lang or "the target language"
            retry_prefix = (
                "Previous output REJECTED: it copied the source instead of translating. "
                f"Translate EVERY visible sentence into {lang}. Do NOT repeat any source "
                "sentence verbatim. The final output must be written entirely in "
                f"{lang} with no sentences left in the source language "
                "(when translating from Chinese: zero Chinese characters may remain). "
                "Keep all HTML tags, attributes, attribute values, entities, URLs, and code-like tokens unchanged. "
                "Output translated content only with original HTML preserved.\n\n"
                "Input:\n"
            )
            return f"{retry_prefix}{text}"
        if reason == "calque":
            lang = to_lang or "the target language"
            found = ", ".join(hits or []) or "Sino-Việt grammar particles"
            retry_prefix = (
                "Previous output REJECTED: it was a word-by-word Hán-Việt "
                "calque — every Chinese character was read as its "
                "Sino-Vietnamese sound and Chinese word order was kept "
                f"(markers found: {found}). That is not {lang} at all: "
                "grammar words were left as sound readings (的->đích, "
                "就->tựu, 我->ngã, 了->liễu, 和->hòa, 把->bả) instead of "
                "being translated. Rewrite EVERY sentence in natural "
                "modern Vietnamese grammar and word order "
                "(从...后->'Sau khi...', 和->'và/với', 我->'tôi', "
                "就->'đã/liên', 了->drop or 'xong/rồi', 着->'đang'). "
                "Hán-Việt readings are allowed ONLY for proper nouns, "
                "sects, realms, techniques and item names. "
                f"Translate only visible text nodes into {lang} and keep "
                "all HTML tags, attributes, entities, URLs, and code-like "
                "tokens unchanged. Output translated content only with "
                "original HTML preserved.\n\n"
                "Input:\n"
            )
            return f"{retry_prefix}{text}"
        retry_prefix = (
            "Retry translation strictly. Translate ONLY visible text nodes. "
            "Keep all HTML tags, attributes, attribute values, entities, URLs, and code-like tokens unchanged. "
            "Do not add/remove/reorder tags. Preserve exact tag sequence, line breaks, and <br> separators. "
            "If any HTML tag would be lost, keep that fragment unchanged instead of rewriting it. "
            "Output translated content only with original HTML preserved.\n\n"
            "Input:\n"
        )
        return f"{retry_prefix}{text}"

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

        Paragraph boundaries are not part of the generic HTML structure guard,
        but a response that ends halfway through a chunk commonly loses many
        of them.  Require the translated response to retain at least the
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

    def _has_html_structure_mismatch(self, source_text: str, output_text: str) -> bool:
        if not source_text or not output_text:
            return False

        source_raw = HTML_TAG_PATTERN.findall(source_text or "")
        output_raw = HTML_TAG_PATTERN.findall(output_text or "")
        if not source_raw:
            return False
        if not output_raw:
            return True

        source_tags = [_tag_signature(t) for t in source_raw]
        output_tags = [_tag_signature(t) for t in output_raw]

        # 1) Structural-tag integrity: div/section/span/strong/em/img must be
        #    preserved. Paragraph/line-break boundaries are allowed to change
        #    (models legitimately merge or split paragraphs).
        if sorted(_structural_tags(source_tags)) != sorted(_structural_tags(output_tags)):
            logging.warning(
                "HTML structural tags changed | source=%s | output=%s",
                sorted(_structural_tags(source_tags)),
                sorted(_structural_tags(output_tags)),
            )
            logging.warning("Source text with tags:\n%.500s...", source_text)
            logging.warning("Output text with tags:\n%.500s...", output_text)
            return True

        # 2) Gross content loss: model returned almost nothing.
        source_text_len = len(HTML_TAG_PATTERN.sub("", source_text).strip())
        output_text_len = len(HTML_TAG_PATTERN.sub("", output_text).strip())
        if source_text_len > 0 and output_text_len < 0.3 * source_text_len:
            logging.warning(
                "HTML output lost too much text | source_chars=%s | output_chars=%s",
                source_text_len,
                output_text_len,
            )
            logging.warning("Source text with tags:\n%.500s...", source_text)
            logging.warning("Output text with tags:\n%.500s...", output_text)
            return True

        # 3) Tag-sequence similarity ignoring paragraph boundaries.
        similarity_src = _similarity_tags(source_tags)
        similarity_out = _similarity_tags(output_tags)
        if not similarity_src:
            return False

        similarity = SequenceMatcher(None, similarity_src, similarity_out).ratio()
        mismatch = similarity < self.html_structure_min_similarity
        if mismatch:
            logging.warning(
                "HTML tag similarity too low | similarity=%.4f | threshold=%.4f",
                similarity,
                self.html_structure_min_similarity,
            )
            logging.warning("Source text with tags:\n%.500s...", source_text)
            logging.warning("Output text with tags:\n%.500s...", output_text)
        else:
            logging.debug(
                "HTML tag similarity accepted | similarity=%.4f | threshold=%.4f",
                similarity,
                self.html_structure_min_similarity,
            )
        return mismatch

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

    @staticmethod
    def _has_untranslated_content(source_text: str, output_text: str) -> bool:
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
        if src_cjk >= UNTRANSLATED_CJK_MIN_SOURCE_CHARS:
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

    @staticmethod
    def _split_oversized_chunk(text: str, max_size: int = FALLBACK_MAX_CHUNK_SIZE) -> list[str]:
        if len(text) <= max_size:
            return [text]

        # Prefer semantic block boundaries first to keep tags intact. Only these
        # are considered when one exists: the old code also accepted the ">" of
        # an *opening* tag and, because it kept the right-most match, it routinely
        # cut right after "<p>". The next part then began with naked paragraph
        # text and no opener; models drop such leading fragments, and since <p>
        # boundaries are not structural guards the loss passed validation
        # (chapter 315 lost a spoken line this way after an echo split).
        semantic_tokens = ("</li>", "</p>", "<br>", "<br/>", "<br />")

        chunks: list[str] = []
        cursor = 0
        text_len = len(text)

        while cursor < text_len:
            if text_len - cursor <= max_size:
                chunks.append(text[cursor:])
                break

            window_end = cursor + max_size
            split_idx = -1

            for token in semantic_tokens:
                idx = text.rfind(token, cursor, window_end)
                if idx != -1:
                    candidate = idx + len(token)
                    if candidate > cursor:
                        split_idx = max(split_idx, candidate)

            if split_idx == -1:
                # No block end in the window. Fall back to the nearest tag
                # boundary (just after a '>') so we never split an HTML tag in
                # half, but never *after an opening tag*: move the cut in front
                # of it so the next part still gets its opener.
                tag_end = text.rfind(">", cursor, window_end)
                if tag_end != -1:
                    tag_start = text.rfind("<", cursor, tag_end + 1)
                    raw_tag = text[tag_start:tag_end + 1] if tag_start != -1 else ""
                    is_opening = (
                        raw_tag.startswith("<")
                        and not raw_tag.startswith("</")
                        and not raw_tag.rstrip().endswith("/>")
                    )
                    if is_opening and tag_start > cursor:
                        split_idx = tag_start
                    else:
                        split_idx = tag_end + 1
                else:
                    space = text.rfind(" ", cursor, window_end)
                    split_idx = space + 1 if space != -1 else window_end

            chunks.append(text[cursor:split_idx])
            cursor = split_idx

        return [c for c in chunks if c]

    @staticmethod
    def _is_tag_only_chunk(text: str) -> bool:
        stripped = (text or "").strip()
        if not stripped:
            return True

        if not HTML_TAG_PATTERN.search(stripped):
            return False

        visible_text = HTML_TAG_PATTERN.sub("", stripped)
        return not visible_text.strip()

    @staticmethod
    def _canonicalize_html_tag(tag: str) -> str:
        if not tag:
            return tag

        normalized = tag

        if "[http" in normalized:
            normalized = re.sub(
                r'([\w:-]+)="\[(https?://[^\]\s]+)\]\((https?://[^)\s]+)\)"',
                lambda m: f'{m.group(1)}="{m.group(2)}"' if m.group(2) == m.group(3) else m.group(0),
                normalized,
            )

        return normalized
