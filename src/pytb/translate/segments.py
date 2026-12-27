"""Segment mode: the model gets numbered text segments and the chapter is
rebuilt by substitution, so no HTML is ever sent to it."""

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
    BACKOFF_MULTIPLIER,
    HTML_TAG_PATTERN,
    MAX_BACKOFF_SECONDS,
    REQUEST_TIMEOUT,
    SEGMENT_GROUP_MAX_SPLIT_DEPTH,
    SEGMENT_HANDOFF_AFTER,
    SEGMENT_TRANSPORT_MAX_ATTEMPTS,
    _TranslationStopped,
    _clip_monitor_text,
    _looks_truncated,
)

class SegmentsMixin:
    """Segment mode: numbered text in, numbered text out, HTML rebuilt here."""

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
        chapter_rules_list: list[str] = []
        # cache_key -> (chunk text, prompt sent for it)
        queued: dict[str, tuple[str, str]] = {}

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

            chapter_rules_list.append(chapter_rules)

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
                if cache_key not in queued:
                    # Same context a live request gets: the chapter's rules
                    # were paid for above and are useless unless they are sent.
                    queued[cache_key] = (
                        chunk,
                        self.engine.build_contextual_input(
                            current_chunk=chunk,
                            chapter_rules=chapter_rules,
                            next_source=next_source,
                        ),
                    )
                chapter_entries[-1].append((True, chunk, effective_split_tag, cache_key))

        self._run_batch(queued)

        translated_chapters: list[str] = []
        for chapter_offset, entries in enumerate(chapter_entries):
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
                        chapter_rules=chapter_rules_list[chapter_offset],
                        chapter_number=chapter_numbers[chapter_offset],
                        chapter_file_name=chapter_file_names[chapter_offset],
                        chapter_title=chapter_titles[chapter_offset],
                        should_stop=should_stop,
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
                    chapter_number=chapter_numbers[chapter_offset],
                    chapter_file_name=chapter_file_names[chapter_offset],
                    chapter_title=chapter_titles[chapter_offset],
                )

            translated_chapters.append(assemble_html(translated, split_tag))

        return translated_chapters

    def _run_batch(self, queued: dict[str, tuple[str, str]]) -> None:
        """Send the queued prompts as one batch and cache the good answers.

        A rejected answer is simply not cached: the caller then translates that
        chunk with a live request and its retry ladder.
        """
        if not queued:
            return
        prompts = list(dict.fromkeys(prompt for _, prompt in queued.values()))
        logging.info(f"Submitting {len(prompts)} unique chunks to batch API")
        self.stats["batch_submitted"] += len(prompts)
        answers = self.engine.translate_batch(prompts)
        if len(answers) != len(prompts):
            raise RuntimeError("Batch result size does not match request size")
        self.stats["batch_results"] += len(answers)

        answer_for = dict(zip(prompts, answers))
        for key, (chunk, prompt) in queued.items():
            accepted = self._accept_batch_answer(chunk, answer_for[prompt])
            if accepted is None:
                continue
            self._translation_cache[key] = accepted
            self.stats["chunks_translated"] += 1
            self.stats["source_chars"] += len(chunk)
            self.stats["translated_chars"] += len(accepted)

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
        transport_failures = 0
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
                    position = {
                        "chapter_number": chapter_number,
                        "chapter_file_name": chapter_file_name,
                        "chapter_title": chapter_title,
                        "chunk_index": chunk_index,
                        "total_chunks": total_chunks,
                        "chunk_path": f"{chunk_index}.{seg_id}",
                    }
                    answer = self._translate_chunk(
                        sources[seg_id].core,
                        chapter_rules=chapter_rules,
                        should_stop=should_stop,
                        **position,
                    )
                    results[seg_id] = self._plain_handoff_answer(
                        sources[seg_id].core, answer, position
                    )
                pending = [seg_id for seg_id in pending if seg_id not in results]
                continue

            payload = build_payload([sources[seg_id] for seg_id in pending])
            # Asked for by name: the engine is only in segment mode while the
            # request itself runs, so the generic builder returned the HTML
            # wrapper ("copy every tag") around a list that has no tags.
            prepared = self.engine.build_segment_context_input(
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
            except (RuntimeError, OSError) as error:
                # Anything the engine raises that is *not* a mapping problem is a
                # transport failure: timeout, HTTP 5xx, connection reset, proxy
                # hiccup. Engines wrap all of those into RuntimeError; OSError is
                # what a socket raises before the engine gets to it. Those used to escape this loop and end the whole job
                # ("WebAI request timed out after 240s" killed a 912-chapter run
                # at chapter 558), while the chunk pipeline retries forever. A
                # dead request costs one attempt, not the book.
                self.stats["api_errors"] = self.stats.get("api_errors", 0) + 1
                transport_failures += 1
                logging.warning(
                    "Segment batch %s/%s request failed (attempt %s, %s in a row): %s",
                    chunk_index,
                    total_chunks,
                    attempt,
                    transport_failures,
                    error,
                )
                if should_stop and should_stop():
                    raise _TranslationStopped
                if self.max_tries and attempt >= self.max_tries:
                    raise
                if transport_failures >= SEGMENT_TRANSPORT_MAX_ATTEMPTS:
                    # The endpoint is not flaky, it is gone. Failing here keeps
                    # the record honest ("error" + the engine's message) instead
                    # of looking stuck at "running" with a retry loop behind it.
                    raise RuntimeError(
                        f"Giving up after {transport_failures} failed requests: {error}"
                    ) from error
                time.sleep(
                    min(
                        REQUEST_TIMEOUT * (BACKOFF_MULTIPLIER ** min(attempt - 1, 12)),
                        MAX_BACKOFF_SECONDS,
                    )
                )
                attempt += 1
                continue

            transport_failures = 0
            rejected: dict[int, str] = {}
            for seg_id, value in mapped.items():
                if seg_id not in sources or seg_id in results:
                    continue
                issue, names, hits = self._segment_issues(
                    sources[seg_id].core, value
                )
                if issue is None and _looks_truncated(
                    sources[seg_id].core, value
                ):
                    # A max_tokens cut keeps every number, so only the sentence
                    # ending tells the story.  It used to be checked on the last
                    # id only, which missed a model that joins blocks mid-line
                    # ("…đã chứ**110** Trịnh Hạo …"): the cut segment then keeps
                    # half a sentence at the wrong place.  Measured on 24k real
                    # paragraphs, the rule flags 0.02% — and 5 of those 6 are
                    # genuinely corrupt.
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

    def _plain_handoff_answer(self, source: str, answer: str, position: dict) -> str:
        """Fit a chunk-pipeline answer back into one text segment.

        That pipeline expects HTML, so it accepts the two things a segment was
        just rejected for. A segment is plain text: markup the model added is
        dropped, unless the source itself shows escaped tags. A sentence that is
        still cut off is kept (the chapter must finish) but queued for review.
        """
        if "&lt;" in source:
            answer = HTML_TAG_PATTERN.sub(
                lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"), answer
            )
        else:
            answer = HTML_TAG_PATTERN.sub("", answer).strip() or source
        if _looks_truncated(source, answer):
            self.stats["manual_review_skips"] += 1
            self._record_manual_translation_task(
                source_text=source,
                prepared_prompt="",
                last_attempt_prompt="",
                error_message="Translation still stops mid-sentence",
                attempt=SEGMENT_HANDOFF_AFTER,
                **position,
            )
        return answer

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
                "Previous output REJECTED: it came back partly untranslated — a "
                "whole clause was still Chinese, or the source was copied "
                f"instead of translated. Every \"text\" value must be {lang} end "
                "to end, with no Chinese characters left (except names this book "
                "keeps in Chinese). Do not summarise: translate every clause.\n"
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
