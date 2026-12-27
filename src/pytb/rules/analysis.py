"""Parsing the per-chapter analysis the model writes."""

import json
import logging
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field, asdict

from .text import (  # noqa: F401  (name helpers)
    has_cjk,
    split_name_pair,
    _strip_numbering,
    GlobalRulesState,
)

#: Key of a narration default that names no character ("tôi / cậu").
NARRATION_GENERAL = "Mặc định"


def _heading_body(line: str) -> list[str]:
    """Rules written on the same line as their section heading.

    ``5) Relationships: A -> B: bạn thân; B -> C: anh em`` -> one item per rule.
    The prompt asks for some sections as "one short line", so this is common.
    """
    head, _, body = line.partition(":")
    if "->" in head or "→" in head:              # "2) A -> B: …", no title at all
        body = re.sub(r"^\d+\)\s*", "", line)
    if body.count("->") > 1:
        return [part.strip() for part in body.split(";") if part.strip()]
    return [body.strip()] if body.strip() else []


class AnalysisMixin:
    """Reads and parses the per-chapter analysis, gated by the chapter hash."""

    @staticmethod
    def chars_in_analysis(text: str, known: set[str] | None = None) -> set[str]:
        """Character names mentioned in one chapter's raw analysis output.

        The LLM emits three different shapes — ``1) Characters: A, B``,
        ``1) A, B`` and a bare comma list — so the section-1 line(s) and every
        ``A -> B:`` rule line are all scanned.  Names that are not in
        ``known`` (when given) are dropped; otherwise the caller intersects.
        """
        found: set[str] = set()
        if not text:
            return found
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if "->" in line:                       # speaker -> addressee: form
                left, right = line.split("->", 1)
                right = right.split(":", 1)[0]
                for part in re.split(r"[,;]", left.split(":", 1)[0]) + re.split(r"[,;]", right):
                    name = _strip_numbering(part)
                    if name:
                        name = split_name_pair(name)[1] or name
                        # a Chinese name can never be a dictionary key, so
                        # scoping on it would only add dead weight
                        if name and not has_cjk(name):
                            found.add(name)
                continue
            low = line.lower()
            if low.startswith(("2)", "3)", "4)", "5)", "address", "narration",
                               "default", "fallback", "relationship",
                               "quan hệ")):
                continue                            # other sections, not names
            if low.startswith("1)") or low.startswith("characters"):
                body = line.split(":", 1)[1] if ":" in line else line
            elif ":" in line:
                body = line.split(":", 1)[0]        # "3) Narration…: …" / "A: pronoun"
            else:
                body = line                         # bare comma list
            for part in re.split(r"[,;]", body):
                name = _strip_numbering(part)
                if name:
                    # "白清夏=Bạch Thanh Hạ" scopes on the Vietnamese side —
                    # the Chinese side is never a dictionary key.
                    name = split_name_pair(name)[1] or name
                    if name and not has_cjk(name):
                        found.add(name)
        if known is not None:
            found &= known
        return found

    def get_analysis(self, chapter_number: int | None) -> str | None:
        """Raw LLM output stored for a chapter (if any)."""
        if chapter_number is None:
            return None
        with self._lock:
            return self._chapter_analyses.get(int(chapter_number))

    def has_analysis(self, chapter_number: int | None, content_hash: str | None) -> bool:
        """True when a stored analysis matches this chapter text — the caller
        can skip the analysis LLM call and reuse it verbatim."""
        if chapter_number is None or not content_hash:
            return False
        with self._lock:
            chapter = int(chapter_number)
            return (
                chapter in self._chapter_analyses
                and self._analysis_hashes.get(chapter) == content_hash
            )

    def get_raw_analysis(self, chapter_number: int) -> str | None:
        """Return the raw LLM output for a specific chapter (for UI display)."""
        try:
            chapter = int(chapter_number)
        except (TypeError, ValueError):
            return None
        with self._lock:
            return self._chapter_analyses.get(chapter)

    def get_all_analyses(self) -> dict[int, str]:
        """Return all raw chapter analyses."""
        with self._lock:
            return dict(self._chapter_analyses)

    @property
    def character_count(self) -> int:
        with self._lock:
            return len(self._state.characters)

    @property
    def state(self) -> GlobalRulesState:
        with self._lock:
            return self._state

    @staticmethod
    def _parse_characters(text: str) -> dict[str, list[str]]:
        """Extract '1) Characters: 白清夏=Bạch Thanh Hạ, 陆远秋' section.

        For a ``source=Vietnamese`` pair the Vietnamese side becomes the key
        (that is the canonical spelling); the source form seeds the glossary
        separately via :meth:`_glossary_pairs`.  Plain lists behave exactly
        as before."""
        result = {}
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("1)") or stripped.lower().startswith("characters"):
                # everything after the colon
                part = stripped.split(":", 1)[-1] if ":" in stripped else stripped
                # remove numbering prefix if any
                part = re.sub(r"^[\d\)]+\s*", "", part).strip()
                if part:
                    items = [n.strip() for n in re.split(r"[,;]", part) if n.strip()]
                    for item in items:
                        # one entry per character: "白清夏=Bạch Thanh Hạ" is a
                        # person of its own, not an alias of its neighbour
                        vietnamese = split_name_pair(item)[1]
                        if vietnamese:
                            result[vietnamese] = [vietnamese]
        return result

    @staticmethod
    def _parse_address_rules(text: str) -> dict[str, dict[str, str]]:
        """Extract '2) Address rules:' section."""
        result: dict[str, dict[str, str]] = {}
        in_section = False

        def add(rule: str) -> None:
            # parse "A -> B: xung ho"
            match = re.match(r"(.+?)\s*->\s*(.+?):\s*(.+)", rule)
            if match:
                speaker, target, form = (part.strip() for part in match.groups())
                result.setdefault(speaker, {})[target] = form

        for line in text.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("2)") or stripped.lower().startswith("address"):
                in_section = True
                for rule in _heading_body(stripped):
                    add(rule)
                continue
            if in_section:
                # stop at next section
                if re.match(r"^\d+\)", stripped) or stripped.lower().startswith("narration"):
                    break
                add(stripped)
        return result

    @staticmethod
    def _parse_narration(text: str) -> dict[str, str]:
        """Extract '3) Narration' section."""
        result = {}
        in_section = False

        def add(rule: str) -> bool:
            # parse "char: pronoun" or "char → pronoun"
            match = re.match(r"(.+?):\s*(.+)", rule) or re.match(
                r"(.+?)\s*(?:→|->)\s*(.+)", rule
            )
            if match:
                result[match.group(1).strip()] = match.group(2).strip()
            return bool(match)

        for line in text.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("3)") or stripped.lower().startswith("narration"):
                in_section = True
                for rule in _heading_body(stripped):
                    if not add(rule):
                        # "tôi / cậu": a default for the whole narration
                        result[NARRATION_GENERAL] = rule
                continue
            if in_section:
                low = stripped.lower()
                if (
                    re.match(r"^\d+\)", stripped)
                    or low.startswith("default")
                    or low.startswith("fallback")
                    or low.startswith("relationship")
                    or low.startswith("quan hệ")
                ):
                    break
                add(stripped)
        return result

    @staticmethod
    def _parse_relations(text: str) -> dict[str, dict[str, dict[str, str]]]:
        """Extract the '5) Relationships:' section.

        One line per pair, ``A -> B: quan hệ`` (``A -> B: loại: mô tả`` also
        works — the part before the first ':' inside the value becomes
        ``type``), for example::

            5) Relationships:
               Bùi Duật -> Thẩm Lê Sơ: người yêu
               Thẩm Lê Sơ -> Tạ Trường Yến: bạn thân: cùng bàn hồi cấp 3

        Chinese/pinyin sides are dropped here; they are canonicalised by the
        caller exactly like address rules (see :meth:`merge_from_analysis`).
        """
        result: dict[str, dict[str, dict[str, str]]] = {}
        in_section = False

        def add(rule: str) -> None:
            match = re.match(r"(.+?)\s*->\s*(.+?):\s*(.+)", rule)
            if not match:
                return                       # section title / blank line
            owner, target, value = (part.strip() for part in match.groups())
            if owner.lower().startswith(("relationship", "quan hệ")):
                return
            result.setdefault(owner, {})[target] = {
                "type": value.split(":", 1)[0].strip(),
                "label": value,
            }

        for line in text.splitlines():
            stripped = line.strip()
            low = stripped.lower()
            if not in_section:
                if low.startswith("5)") or low.startswith("relationship") or low.startswith(
                    "quan hệ"
                ):
                    in_section = True
                    for rule in _heading_body(stripped):
                        add(rule)
                continue
            if re.match(r"^\d+\)", stripped):
                break                        # next numbered section ends it
            add(stripped)
        return result

    @staticmethod
    def _parse_fallback(text: str) -> str:
        """Extract '4) Default fallback' line."""
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("4)") or stripped.lower().startswith("default fallback"):
                part = stripped.split(":", 1)[-1] if ":" in stripped else stripped
                part = re.sub(r"^[\d\)]+\s*", "", part).strip()
                part = re.sub(r"^default fallback:?\s*", "", part, flags=re.IGNORECASE).strip()
                return part
        return ""
