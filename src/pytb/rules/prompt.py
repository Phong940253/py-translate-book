"""Rendering the rules block the model receives."""

import json
import logging
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field, asdict

from .text import (  # noqa: F401  (name helpers)
    RELATION_HEAD,
    _target_in_scope,
    _relation_text,
)


class PromptMixin:
    """Renders the scoped, budgeted block of rules for one chapter."""

    def to_prompt_text(
        self,
        only: set[str] | None = None,
        budget: int | None = None,
    ) -> str:
        """Render the global rules as plain text for injection into the
        translation prompt (inside <CHAPTER_RULES> tags).

        only   — render only these characters (keeps the prompt scoped to the
                 characters actually present in the chapter being translated);
                 ``None`` renders the whole dictionary.  An empty/unknown set
                 falls back to the full dictionary rather than an empty block.
        budget — hard cap in characters.  The small narration/fallback block
                 is reserved first, then the name header, then as many address
                 rules as fit (most recently active characters first), then the
                 relationship block, so the prompt never grows past the cap no
                 matter how many characters accumulate.
        """
        with self._lock:
            scope = None
            if only:
                scope = {str(n).strip() for n in only if str(n).strip()} or None
            names = self._ordered_names(scope)
            if scope is not None and not names:
                # The scope named nothing we know — render the budgeted full
                # dictionary instead of an empty <CHAPTER_RULES> block.
                scope = None
                names = self._ordered_names(None)
            tail = self._tail_text(budget)

            reserve = (len(tail) + 1) if tail else 0
            limit = None if budget is None else max(0, int(budget) - reserve)

            lines = self._header_lines(names, limit)
            # ``limit`` already leaves room for the tail.
            used = sum(len(line) + 1 for line in lines)
            for line in self._rule_lines(scope):
                size = len(line) + 1
                if limit is not None and used + size > limit:
                    break
                lines.append(line)
                used += size

            # Relationships (quan hệ) — the header travels with the first pair
            # so a truncated block can never leave a dangling section title.
            first_relation = True
            for line in self._relation_lines(scope):
                if first_relation:
                    first_relation = False
                    block = ([""] if lines else []) + [RELATION_HEAD, line]
                    size = sum(len(item) + 1 for item in block)
                    if limit is not None and used + size > limit:
                        break
                    lines.extend(block)
                    used += size
                    continue
                size = len(line) + 1
                if limit is not None and used + size > limit:
                    break
                lines.append(line)
                used += size

            if tail:
                if lines:
                    lines.append("")
                lines.append(tail)
            return "\n".join(lines)

    def _ordered_names(self, scope: set[str] | None) -> list[str]:
        seen_order = {name: i for i, name in enumerate(self._state.characters)}
        names = [
            name for name in self._state.characters
            if scope is None or name in scope
        ]
        names.sort(key=lambda n: (-self._state.characters[n].last_seen, seen_order[n]))
        return names

    def _rule_lines(self, scope: set[str] | None):
        for name in self._ordered_names(scope):
            items = list(self._state.characters[name].calls.items())
            if scope is not None:
                items = [kv for kv in items if _target_in_scope(kv[0], scope)]
            for target, form in items:
                yield f"  {name} -> {target}: {form}"

    def _relation_lines(self, scope: set[str] | None):
        for owner in self._ordered_names(scope):
            items = list(self._state.characters[owner].relations.items())
            if scope is not None:
                items = [kv for kv in items if _target_in_scope(kv[0], scope)]
            for target, info in items:
                yield f"  {owner} -> {target}: {_relation_text(info)}"

    def _header_lines(self, names: list[str], limit: int | None) -> list[str]:
        if not names:
            return []
        rule_head = "Address rules (global — must follow consistently):"
        if limit is None:
            keep = names
        else:
            # fixed cost: "Characters: " + blank line + section header
            used = len("Characters: ") + 1 + 1 + len(rule_head) + 1
            keep = []
            for name in names:
                add = len(name) + (2 if keep else 0)   # ", " separator
                if used + add > limit:
                    break
                used += add
                keep.append(name)
            if not keep:
                return []
        return ["Characters: " + ", ".join(keep), "", rule_head]

    def _tail_text(self, budget: int | None = None) -> str:
        fallback = ""
        if self._state.fallback:
            fallback = f"Default fallback: {self._state.fallback}"
        lines = []
        if self._state.narration_defaults:
            head = "Narration defaults:"
            # At most half the budget: the names and rules need the rest.
            room = None if budget is None else int(budget) // 2 - len(fallback) - len(head) - 3
            for ctx, pronoun in self._state.narration_defaults.items():
                line = f"  {ctx}: {pronoun}"
                if room is not None:
                    room -= len(line) + 1
                    if room < 0:
                        break
                lines.append(line)
            if lines:
                lines = [head, *lines, ""]
        if fallback:
            lines.append(fallback)
        return "\n".join(lines)
