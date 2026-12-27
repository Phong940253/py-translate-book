"""Chunk mode (the legacy path) and its retry ladder."""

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
    DEFAULT_MANUAL_REVIEW_FILE,
    ECHO_SPLIT_AFTER_ATTEMPTS,
    ECHO_SPLIT_MAX_DEPTH,
    ECHO_SPLIT_MIN_CHARS,
    FALLBACK_MAX_CHUNK_SIZE,
    HTML_TAG_PATTERN,
    HTTP500_MANUAL_RECORDS_PER_CHUNK,
    MAX_BACKOFF_SECONDS,
    PINYIN_MAPPING_REFUSAL_AFTER,
    PINYIN_UNKNOWN_AUTO_WHITELIST_AFTER,
    REQUEST_TIMEOUT,
    SHORT_UNTRANSLATED_MAX_ATTEMPTS,
    UNTRANSLATED_ECHO_MIN_VISIBLE_CHARS,
    UNTRANSLATED_MANUAL_QUEUE_EVERY,
    _CalqueOutput,
    _PinyinOutput,
    _TranslationStopped,
    _UntranslatedOutput,
    _clip_monitor_text,
    _repair_wrapper_balance,
)

class ChunksMixin:
    """Chunk mode and its retry ladder (the legacy path)."""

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

                self._check_chunk_output(text, result)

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
                    if (
                        untranslated_streak >= SHORT_UNTRANSLATED_MAX_ATTEMPTS
                        and len(text) < UNTRANSLATED_ECHO_MIN_VISIBLE_CHARS
                    ):
                        # Splitting cannot help a line this short and the model
                        # has refused it enough times: take the answer (the
                        # chapter must finish) and queue the chunk, so the line
                        # is repaired by hand or by retranslate_chapters.py
                        # rather than looping for hours.
                        self.stats["manual_review_skips"] += 1
                        self._record_manual_translation_task(
                            source_text=text,
                            prepared_prompt=prepared_input,
                            last_attempt_prompt=text_to_translate,
                            error_message=(
                                f"{last_error} "
                                f"({untranslated_streak} attempts; short segment,"
                                " giving up and keeping the answer)"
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
                            "SHORT_UNTRANSLATED_GIVE_UP | %d-char segment kept its"
                            " answer after %d attempts",
                            len(text),
                            untranslated_streak,
                        )
                        return result if result is not None else text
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

    def _check_chunk_output(self, text: str, result: str | None) -> None:
        """Raise when a (normalised) chunk answer must not reach the book."""
        if not (result or "").strip():
            # An empty answer passes every tag guard when the source carries no
            # tag (a single text segment), so it must be rejected explicitly or
            # it would blank the chapter.
            raise ValueError("Model output is empty")
        if self._is_html_tag_missing(text, result):
            raise ValueError("Model output lost HTML tags")
        if self._has_paragraph_completeness_mismatch(text, result):
            raise ValueError("Model output lost too many paragraphs")
        if self._has_untranslated_content(text, result):
            raise _UntranslatedOutput("Model output left source text untranslated")
        pinyin_hits = self._detect_pinyin_names(text, result)
        if pinyin_hits:
            raise _PinyinOutput(
                "Model output used pinyin for names: " + ", ".join(pinyin_hits),
                pinyin_hits,
            )
        calque_hits = self._detect_hanviet_calque(text, result)
        if calque_hits:
            raise _CalqueOutput(
                "Model output is a word-by-word Hán-Việt calque: "
                + ", ".join(calque_hits),
                calque_hits,
            )

    def _accept_batch_answer(self, text: str, answer: str | None) -> str | None:
        """A batch answer after the usual repairs, or None when it fails the
        checks every live answer goes through (the chunk is then requested
        again on its own)."""
        result = self._normalize_model_output(answer or "", text)
        result = _repair_wrapper_balance(text, result)
        try:
            self._check_chunk_output(text, result)
        except ValueError as error:
            logging.warning("Batch answer rejected, retrying the chunk: %s", error)
            return None
        return result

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
    def _split_oversized_chunk(text: str, max_size: int = FALLBACK_MAX_CHUNK_SIZE) -> list[str]:
        if len(text) <= max_size:
            return [text]

        # Prefer semantic block boundaries first to keep tags intact. Only these
        # are considered when one exists: the old code also accepted the ">" of
        # an *opening* tag and, because it kept the right-most match, it routinely
        # cut right after "<p>". The next part then began with naked paragraph
        # text and no opener; models drop such leading fragments, and since a
        # dangling <p> is not counted by the tag guard the loss passed
        # validation (chapter 315 lost a spoken line this way after an echo
        # split).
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
