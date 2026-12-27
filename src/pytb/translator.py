"""Translation core: one class, assembled from four mixins.

``Translator`` used to be a 2 445-line module. The behaviour is unchanged; the
methods now live in ``pytb/translate/`` next to the thresholds they use:

* ``segments.py``  segment mode (numbered text segments, HTML never sent)
* ``chunks.py``    chunk mode (the legacy path) and its retry ladder
* ``repair.py``    output validation and repair
* ``names.py``     character consistency and the rules block

Everything at module level — thresholds, regexes, the repair helpers — moved to
``common.py`` and is re-exported here, so ``from pytb.translator import X`` keeps
working for the tools and tests that import those names.
"""

from .translate import chunks as _chunks
from .translate import names as _names
from .translate import repair as _repair
from .translate import segments as _segments
from .global_rules import GlobalRulesManager
from .segmenter import (
    DEFAULT_SEGMENT_MAX_CHARS,
    DEFAULT_SEGMENT_MAX_SEGMENTS,
)
from .translate.common import (  # noqa: F401  (re-exported)
    DEFAULT_MAX_TRIES,
    REQUEST_TIMEOUT,
    BACKOFF_MULTIPLIER,
    MAX_BACKOFF_SECONDS,
    FALLBACK_MAX_CHUNK_SIZE,
    DEFAULT_PARAGRAPH_COMPLETENESS_RATIO,
    HTML_TAG_PATTERN,
    DEFAULT_MANUAL_REVIEW_FILE,
    _CJK_RE,
    _LETTER_RE,
    UNTRANSLATED_CJK_MIN_SOURCE_CHARS,
    UNTRANSLATED_CJK_MAX_REMAIN_CHARS,
    UNTRANSLATED_CJK_MAX_REMAIN_RATIO,
    UNTRANSLATED_CJK_LEAK_RATIO,
    UNTRANSLATED_CJK_LEAK_MIN_CHARS,
    UNTRANSLATED_ECHO_MIN_VISIBLE_CHARS,
    UNTRANSLATED_ECHO_MAX_SIMILARITY,
    UNTRANSLATED_MANUAL_QUEUE_EVERY,
    ECHO_SPLIT_AFTER_ATTEMPTS,
    ECHO_SPLIT_MIN_CHARS,
    ECHO_SPLIT_MAX_DEPTH,
    HTTP500_MANUAL_RECORDS_PER_CHUNK,
    PINYIN_UNKNOWN_AUTO_WHITELIST_AFTER,
    PINYIN_MAPPING_REFUSAL_AFTER,
    MONITOR_TEXT_MAX,
    _clip_monitor_text,
    _SOURCE_END_RE,
    _OUTPUT_END_RE,
    _looks_truncated,
    SEGMENT_HANDOFF_AFTER,
    SEGMENT_MAP_SPLIT_AFTER,
    SEGMENT_GROUP_MAX_SPLIT_DEPTH,
    _UntranslatedOutput,
    _PinyinOutput,
    _CalqueOutput,
    _TranslationStopped,
    _TAG_NAME_RE,
    _normalize_tag_name,
    _WRAPPER_REPAIR_TAGS,
    _count_tag_kind,
    _repair_wrapper_balance,
    _tag_name_of,
    _tag_balance,
    _repair_surplus_closes,
    _BARE_P_CLOSE_RE,
    _repair_bare_p_close,
)


class Translator(
    _segments.SegmentsMixin,
    _chunks.ChunksMixin,
    _repair.RepairMixin,
    _names.NamesMixin,
):


    def __init__(
        self,
        engine,
        split_tag="<br>",
        illustration_manager=None,
        consistency_config: dict | None = None,
        fallback_max_chunk_size: int = FALLBACK_MAX_CHUNK_SIZE,
        max_tries: int | None = DEFAULT_MAX_TRIES,
        paragraph_completeness_ratio: float = DEFAULT_PARAGRAPH_COMPLETENESS_RATIO,
        max_cjk_ratio: float = UNTRANSLATED_CJK_LEAK_RATIO,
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
        # Share of visible characters that may still be Chinese in one output
        # segment (see UNTRANSLATED_CJK_LEAK_RATIO).
        self.max_cjk_ratio = min(
            1.0,
            # 0 is a real setting (no Chinese tolerated), only None is "unset".
            max(0.0, float(
                UNTRANSLATED_CJK_LEAK_RATIO if max_cjk_ratio is None else max_cjk_ratio
            )),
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
            "api_errors": 0,
            "source_chars": 0,
            "translated_chars": 0,
            "api_calls": 0,
            "api_time_total_ms": 0.0,
            "api_time_last_ms": 0.0,
            "current_chunk": None,
        }

