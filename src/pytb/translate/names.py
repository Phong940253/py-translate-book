"""Character consistency: analyse a chapter's names, keep the glossary inside
its budget, and render the rules block for the prompt."""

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

class NamesMixin:
    """Chapter name analysis, the glossary budget and the prompt block."""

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
                    cached,
                    chapter_number,
                    content_hash=chapter_hash,
                    source_text=content,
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
                        rules,
                        chapter_number,
                        content_hash=chapter_hash,
                        source_text=content,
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
        # Only what is asked now counts as attempted; the rest waits its turn.
        todo = todo[:12]
        self._name_repair_attempted.update(todo)
        try:
            reply = self.engine.repair_names(todo, excerpt) or ""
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
            f"asked={len(todo)} fixes={len(fixes)} "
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
