"""Global cross-chapter rules manager for translation consistency.

Maintains a cumulative character dictionary that evolves as the translator
processes each chapter.  Each entry holds the xưng-hô rules (``calls``), the
pronoun defaults (``pronouns``) **and its relationships** (``relations``:
bố con, vợ chồng, hàng xóm, bạn thân, thanh mai trúc mã, người yêu, …), so a
character and everything known about them live in one object.  Rules are
persisted to disk so they survive server restarts and can be inspected/edited
by the user.

The dictionary grows without bound (78k+ characters on a long book), so the
prompt text is *scoped* to the characters of the chapter being translated
(``only=``) and *capped* (``budget=``) — narration defaults and the fallback
line are always reserved a place.

The implementation lives in ``pytb/rules/``: ``text.py`` (pure name helpers),
``store.py`` (the file and name resolution), ``prompt.py`` (the prompt block) and
``analysis.py`` (parsing what the model wrote). ``GlobalRulesManager`` here is
just the composition, and every module-level name is re-exported, so
``from pytb.global_rules import X`` keeps working.
"""

import json
import logging
import os
import re
import threading
import time
import unicodedata

from pytb.rules.analysis import AnalysisMixin
from pytb.rules.prompt import PromptMixin
from pytb.rules.store import StoreMixin
from pytb.rules.text import (  # noqa: F401  (re-exported)
    _CJK_RE,

    _PINYIN_SYLLABLES,

    _VN_COMMON_SYLLABLES,

    _VN_COMMON_PINYIN,

    _NAME_CANDIDATE_RE,

    _MIXED_GARBLE_RE,

    _LATIN_RE,

    RELATION_HEAD,

    has_cjk,

    _CJK_NAME_RE,

    PROMPT_TEMPLATE_NAMES,

    LEGACY_PROMPT_EXAMPLE_NAMES,

    _token_surfaces,

    _token_is_foreign,

    _line_is_foreign,

    names_absent_from_source,

    strip_names,

    strip_names_absent_from_source,

    fold_name,

    looks_like_pinyin,

    _safe_to_rewrite,

    _COMMON_WORDS,

    _risky_as_surface,

    _inside_known_name,

    split_name_pair,

    parse_repair_output,

    _norm_chapter_map,

    _strip_numbering,

    _target_in_scope,

    _norm_relations,

    _relation_text,

    CharacterEntry,

    prune_names,

    _norm_glossary,

    GlobalRulesState,
)


class GlobalRulesManager(StoreMixin, PromptMixin, AnalysisMixin):
    def __init__(self, path: str):
        self._path = path
        self._state = GlobalRulesState()
        self._lock = threading.Lock()
        self._chapter_analyses: dict[int, str] = {}  # chapter_number -> raw LLM output
        self._analysis_hashes: dict[int, str] = {}   # chapter_number -> sha1(content)
        # Names the analysis produced that we refuse to make dictionary keys
        # (pinyin/Chinese with no known mapping) — kept for the repair pass
        # and the names report instead of teaching the model a wrong spelling.
        self._pending_names: dict[str, str] = {}     # name -> reason
        self._disk_mtime: float = 0.0                # of our last load/save
        self._save_blocked = False                   # the file could not be read
        # What the last load/save left both on disk and in memory.
        self._synced_glossary: dict[str, dict[str, list[str]]] = {}
        self._synced_whitelist: set[str] = set()

