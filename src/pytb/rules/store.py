"""The rules file: load, save, sanitize, and the name resolution that
both the prompt and the repair path use."""

import json
import logging
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field, asdict

from ..epub_utils import replace_with_retry
from .text import (  # noqa: F401  (name helpers)
    _CJK_RE,
    _PINYIN_SYLLABLES,
    _VN_COMMON_PINYIN,
    _NAME_CANDIDATE_RE,
    _MIXED_GARBLE_RE,
    _LATIN_RE,
    has_cjk,
    LEGACY_PROMPT_EXAMPLE_NAMES,
    names_absent_from_source,
    strip_names,
    strip_names_absent_from_source,
    fold_name,
    _safe_to_rewrite,
    _risky_as_surface,
    _inside_known_name,
    split_name_pair,
    parse_repair_output,
    _norm_chapter_map,
    _norm_relations,
    CharacterEntry,
    prune_names,
    _norm_glossary,
    GlobalRulesState,
)

#: The list-valued fields of a glossary entry.
GLOSSARY_LISTS = ("variants", "cn", "pinyin")


class StoreMixin:
    """The rules file and the name resolution the prompt and repair paths share."""

    def load(self) -> None:
        """Load state from disk.  Missing file → start empty.

        A file that cannot be parsed (a typo in a hand edit) is moved aside and
        one that cannot be opened blocks saving: the next chapter's save would
        otherwise replace the whole dictionary with an empty one.
        """
        try:
            if os.path.exists(self._path):
                data = self._read_file()
                self._state = GlobalRulesState.from_dict(data)
                # JSON object keys are strings — normalise back to chapter numbers
                # so a restarted job can still find (and reuse) past analyses.
                self._chapter_analyses = _norm_chapter_map(data.get("_chapter_analyses"))
                self._analysis_hashes = _norm_chapter_map(data.get("_analysis_hashes"))
                self._pending_names = {
                    str(k): str(v)
                    for k, v in (data.get("_pending_names") or {}).items()
                }
                self._disk_mtime = os.path.getmtime(self._path)
                logging.info(
                    "Loaded global rules: %d characters, %d glossary entries",
                    len(self._state.characters),
                    len(self._state.name_glossary),
                )
                # Heal a file that still carries the old prompt example: the
                # pair is not a character of any book here, and leaving it in
                # keeps the model repeating it (see LEGACY_PROMPT_EXAMPLE_NAMES).
                pruned = prune_names(data, LEGACY_PROMPT_EXAMPLE_NAMES)
                if any(pruned.values()):
                    self._state = GlobalRulesState.from_dict(data)
                    self._chapter_analyses = _norm_chapter_map(
                        data.get("_chapter_analyses")
                    )
                    logging.info(
                        "Dropped prompt-example names from %s: %s",
                        self._path,
                        ", ".join(f"{k}={v}" for k, v in pruned.items() if v),
                    )
                    self.save()
            self._remember_synced()
        except OSError as exc:
            logging.warning("Cannot open global rules, they will not be saved: %s", exc)
            self._state = GlobalRulesState()
            self._save_blocked = True
        except (ValueError, TypeError, AttributeError) as exc:
            logging.warning("Failed to load global rules: %s", exc)
            self._state = GlobalRulesState()
            self._save_blocked = not self._set_aside()

    def _read_file(self) -> dict:
        """The rules JSON; Notepad's UTF-8 BOM is accepted."""
        with open(self._path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("the rules file is not a JSON object")
        return data

    def _set_aside(self) -> bool:
        """Keep an unparsable rules file next to the new one."""
        kept = f"{self._path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
        try:
            os.replace(self._path, kept)
        except OSError as exc:
            logging.warning("Could not set the broken rules file aside: %s", exc)
            return False
        logging.warning("The broken rules file was kept as %s", kept)
        return True

    def _remember_synced(self) -> None:
        """Snapshot what disk and memory agree on, so a later hand edit can be
        told apart from what this process has learned since."""
        self._synced_glossary = {
            entry["canonical"]: {key: list(entry[key]) for key in GLOSSARY_LISTS}
            for entry in self._state.name_glossary
        }
        self._synced_whitelist = set(self._state.name_whitelist)

    def _add_learned(self, disk_glossary: list[dict]) -> list[dict]:
        """The glossary on disk plus the names learned since the last sync."""
        by_name = {entry["canonical"]: entry for entry in disk_glossary}
        for entry in self._state.name_glossary:
            name = entry["canonical"]
            synced = self._synced_glossary.get(name)
            target = by_name.get(name)
            if target is None:
                if synced is None:           # new here; otherwise the user removed it
                    disk_glossary.append(entry)
                continue
            for key in GLOSSARY_LISTS:
                known = (synced or {}).get(key, [])
                target[key].extend(
                    value for value in entry[key]
                    if value not in known and value not in target[key]
                )
        return disk_glossary

    def _refresh_user_fields_from_disk(self) -> bool:
        """Let hand-edits win: re-read ``name_glossary``/``name_whitelist`` and
        every character's ``relations`` from disk when the file changed under
        us, so saving the (machine owned) analyses never reverts an edit the
        user made in their editor.  Lock held.

        False means the file must not be overwritten right now."""
        try:
            mtime = os.path.getmtime(self._path)
        except OSError:
            return True
        if not self._disk_mtime or mtime == self._disk_mtime:
            return True
        try:
            data = self._read_file()
        except OSError as exc:
            logging.warning("Could not re-read user-owned fields: %s", exc)
            return False
        except ValueError as exc:
            logging.warning("The edited rules file is not valid JSON: %s", exc)
            return self._set_aside()
        if "name_glossary" in data:
            disk_glossary = self._add_learned(_norm_glossary(data.get("name_glossary")))
            if disk_glossary != self._state.name_glossary:
                logging.info("Adopting hand-edited name_glossary from disk (%d entries)",
                             len(disk_glossary))
                self._state.name_glossary = disk_glossary
        if "name_whitelist" in data:
            disk_whitelist = [
                str(v).strip() for v in data.get("name_whitelist", []) if str(v).strip()
            ]
            disk_whitelist += [
                name for name in self._state.name_whitelist
                if name not in self._synced_whitelist and name not in disk_whitelist
            ]
            if disk_whitelist != self._state.name_whitelist:
                logging.info("Adopting hand-edited name_whitelist from disk (%d entries)",
                             len(disk_whitelist))
                self._state.name_whitelist = disk_whitelist
        self._adopt_relations(data)
        return True

    def _adopt_relations(self, data: dict) -> None:
        """Take over the relations of a rules file edited by someone else."""
        # Relationships live inside ``characters`` now, so they are adopted
        # per *pair*, never per map: replacing the whole map threw away the
        # relations this process had just merged (every rules file on this
        # machine had 0 pairs against 6 393 stored analyses).  A hand-written
        # pair wins, a newer chapter wins, and a pair the disk does not know is
        # kept — a stale copy written by another process must not delete
        # knowledge.  Entries without a ``relations`` key are left alone.
        disk_characters = data.get("characters")
        if isinstance(disk_characters, dict):
            adopted = 0
            for name, raw in disk_characters.items():
                if not isinstance(raw, dict) or "relations" not in raw:
                    continue
                disk_relations = _norm_relations(raw.get("relations"))
                entry = self._state.characters.get(name)
                if entry is None:
                    if disk_relations:
                        self._state.characters[name] = CharacterEntry(
                            relations=disk_relations
                        )
                        adopted += 1
                    continue
                for target, info in disk_relations.items():
                    current = entry.relations.get(target)
                    if current is None:
                        wins = True
                    elif info["source"] == "user" and current.get("source") != "user":
                        wins = True
                    elif info["source"] == current.get("source") == "user":
                        wins = info != current
                    else:
                        wins = int(info.get("chapter") or 0) > int(
                            current.get("chapter") or 0
                        )
                    if wins and info != current:
                        entry.relations[target] = info
                        adopted += 1
            if adopted:
                logging.info(
                    "Adopting hand-edited relations from disk (%d characters)",
                    adopted,
                )

    def save(self) -> None:
        """Persist state to disk."""
        try:
            with self._lock:
                if self._save_blocked or not self._refresh_user_fields_from_disk():
                    logging.warning("Global rules not saved: %s is unreadable", self._path)
                    return
                self._state.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
                data = self._state.to_dict()
                data["_chapter_analyses"] = self._chapter_analyses
                data["_analysis_hashes"] = self._analysis_hashes
                data["_pending_names"] = self._pending_names
                os.makedirs(os.path.dirname(self._path), exist_ok=True)
                # Swapped in whole: a worker killed mid-write used to leave a
                # truncated file, which the next run then read as "no rules".
                temp_path = f"{self._path}.tmp"
                with open(temp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                replace_with_retry(temp_path, self._path)
                self._disk_mtime = os.path.getmtime(self._path)
                self._remember_synced()
        except Exception as exc:
            logging.warning("Failed to save global rules: %s", exc)

    def merge_from_analysis(
        self,
        llm_output: str,
        chapter_number: int | None = None,
        content_hash: str | None = None,
        source_text: str | None = None,
    ) -> None:
        """Parse LLM consistency output and merge into global state.

        ``content_hash`` fingerprints the chapter text the analysis was made
        from, so the next run can reuse the stored analysis instead of paying
        for another LLM call (see :meth:`has_analysis`).  ``source_text`` is
        that chapter: names it does not contain are dropped before merging.

        Expected LLM output format::

            1) Characters: 陈着=Trần Trứ, 黄柏涵=Hoàng Bách Hàm
            2) Address rules:
               陈着 -> 黄柏涵: xưng "mày", gọi "tao"
               黄柏涵 -> 陈着: xưng "tao", gọi "mày"
            3) Narration: Trần Trứ → "hắn"
            4) Default fallback: xưng "tao"
            5) Relationships: 陈着 -> 黄柏涵: bạn thân

        Every name goes through :meth:`canonical_name` first: a spelling the
        glossary already knows folds onto the canonical one, Chinese/pinyin
        names with no known mapping never become dictionary keys (they are
        parked as *pending* for the repair pass instead), and
        ``source=Vietnamese`` pairs seed the glossary automatically — a new
        book therefore builds its own Chinese → Vietnamese name map as the
        chapters go by, with no manual migration step.
        """
        if not llm_output or not llm_output.strip():
            return

        # A name the chapter never mentions cannot be one of its characters:
        # drop it before it reaches the glossary (see the helper's docstring).
        if source_text:
            llm_output = strip_names_absent_from_source(llm_output, source_text)
            if not llm_output.strip():
                return

        with self._lock:
            if chapter_number is not None:
                self._chapter_analyses[chapter_number] = llm_output
                if content_hash:
                    self._analysis_hashes[chapter_number] = content_hash

            # Seed the glossary from "source=Vietnamese" pairs.
            for alias, vietnamese in self._glossary_pairs(llm_output):
                if not vietnamese:
                    continue
                self._add_glossary_entry_locked(
                    canonical=vietnamese,
                    cn=alias if has_cjk(alias) else None,
                    pinyin=alias if alias and not has_cjk(alias) else None,
                )

            characters = self._parse_characters(llm_output)
            address_rules = self._parse_address_rules(llm_output)
            narration = self._parse_narration(llm_output)
            fallback = self._parse_fallback(llm_output)
            relations = self._parse_relations(llm_output)

            # Merge characters
            for char_name, aliases in characters.items():
                resolved = self._resolve_locked(char_name)
                if resolved is None:
                    continue
                if resolved not in self._state.characters:
                    self._state.characters[resolved] = CharacterEntry()
                entry = self._state.characters[resolved]
                self._touch(entry, chapter_number)
                for alias in aliases:
                    if has_cjk(alias) or self._pinyin_suspicious_locked(alias):
                        resolved_alias = self._resolve_locked(alias)
                        if resolved_alias is None:
                            continue
                        alias = resolved_alias
                    if alias != resolved and alias not in entry.names:
                        entry.names.append(alias)

            # Merge address rules: only ADD new rules, never overwrite existing
            for speaker, targets in address_rules.items():
                speaker_key = self._resolve_locked(speaker)
                if speaker_key is None:
                    continue
                if speaker_key not in self._state.characters:
                    self._state.characters[speaker_key] = CharacterEntry()
                entry = self._state.characters[speaker_key]
                self._touch(entry, chapter_number)
                for target, form in targets.items():
                    target_key = self._resolve_target_locked(target)
                    if target_key is None:
                        continue
                    if target_key not in entry.calls:
                        entry.calls[target_key] = form
                    # If existing rule is different, log a conflict but keep old
                    elif entry.calls[target_key] != form:
                        logging.info(
                            "Rule conflict %s→%s: keeping '%s', new '%s' ignored",
                            speaker_key, target_key, entry.calls[target_key], form,
                        )

            # Merge relationships (bố con, vợ chồng, hàng xóm, bạn thân,
            # thanh mai trúc mã, người yêu, …) into the owning character's
            # entry.  Unlike address rules this is NOT add-only: a relationship
            # changes as the story goes on (bạn thân -> người yêu -> vợ), so the
            # newest chapter wins — except over a pair the user wrote by hand,
            # which is never overwritten.  Both endpoints are materialised as
            # character entries so the pair survives chapter scoping (a target
            # that is not a dictionary key would be scoped out of the prompt).
            chapter_key = int(chapter_number or 0)
            for owner, targets in relations.items():
                owner_key = self._resolve_locked(owner)
                if owner_key is None:
                    continue
                entry = self._state.characters.setdefault(owner_key, CharacterEntry())
                self._touch(entry, chapter_number)
                for target, info in targets.items():
                    target_key = self._resolve_target_locked(target)
                    if target_key is None:
                        continue
                    incoming = {
                        "type": info.get("type", ""),
                        "label": info.get("label", ""),
                        "chapter": chapter_key,
                        "source": "analysis",
                    }
                    existing = entry.relations.get(target_key)
                    known = int((existing or {}).get("chapter") or 0)
                    if existing is None:
                        entry.relations[target_key] = incoming
                    elif existing.get("source") == "user":
                        logging.info(
                            "Relation %s->%s: kept the hand-written '%s', analysis "
                            "'%s' ignored", owner_key, target_key,
                            existing.get("label"), incoming["label"],
                        )
                    elif chapter_key and known and chapter_key < known:
                        logging.info(
                            "Relation %s->%s: ch %d is older than ch %d, kept",
                            owner_key, target_key, chapter_key, known,
                        )
                    else:
                        if (existing.get("type"), existing.get("label")) != (
                            incoming["type"], incoming["label"]
                        ):
                            logging.info(
                                "Relation %s->%s: ch %d updates '%s' -> '%s'",
                                owner_key, target_key, chapter_key,
                                existing.get("label"), incoming["label"],
                            )
                        entry.relations[target_key] = incoming
                    if "," not in target_key:
                        other = self._state.characters.setdefault(
                            target_key, CharacterEntry()
                        )
                        self._touch(other, chapter_number)

            # Merge narration defaults (only fill missing)
            for ctx, pronoun in narration.items():
                ctx_key = self._resolve_locked(ctx)
                if ctx_key is None or ctx_key in self._state.narration_defaults:
                    continue
                self._state.narration_defaults[ctx_key] = pronoun

            # Fallback
            if fallback and not self._state.fallback:
                self._state.fallback = fallback

    @property
    def glossary(self) -> list[dict]:
        with self._lock:
            return [dict(entry) for entry in self._state.name_glossary]

    @property
    def whitelist(self) -> list[str]:
        with self._lock:
            return list(self._state.name_whitelist)

    @property
    def pending(self) -> dict[str, str]:
        """Names the analysis produced that we refused to memorise
        (pinyin/Chinese with no mapping yet) — input for the repair pass."""
        with self._lock:
            return dict(self._pending_names)

    def add_to_whitelist(self, name: str) -> None:
        value = (name or "").strip()
        if not value:
            return
        with self._lock:
            if value not in self._state.name_whitelist:
                self._state.name_whitelist.append(value)
            self._pending_names.pop(value, None)

    def remove_pinyin_mapping(self, name: str) -> None:
        """Drop a pinyin surface from every glossary group.

        Used when the model refuses the same correction repeatedly: the form
        was attached to the wrong name (another character happens to read
        alike — "Dao Dao" is a fair rendering of 瑶瑶, not of 迟笨笨), and
        keeping the mapping would flag correct output forever.
        """
        value = (name or "").strip()
        if not value:
            return
        with self._lock:
            for entry in self._state.name_glossary:
                if value in entry["pinyin"]:
                    entry["pinyin"] = [
                        p for p in entry["pinyin"] if p != value
                    ]
            self._pending_names.pop(value, None)

    def add_glossary_entry(
        self,
        canonical: str,
        cn: str | None = None,
        pinyin: str | None = None,
        variant: str | None = None,
    ) -> None:
        with self._lock:
            self._add_glossary_entry_locked(canonical, cn=cn, pinyin=pinyin, variant=variant)

    def _add_glossary_entry_locked(
        self,
        canonical: str,
        cn: str | None = None,
        pinyin: str | None = None,
        variant: str | None = None,
    ) -> None:
        """Upsert one glossary group.  Chinese is never stored as the
        canonical spelling — it belongs on the ``cn`` side of the pair."""
        canonical = (canonical or "").strip()
        # a comma list is a description, not a name (legacy maps carried a few)
        if not canonical or has_cjk(canonical) or "," in canonical:
            return
        folded = fold_name(canonical)
        entry = next(
            (e for e in self._state.name_glossary if e["canonical"] == canonical), None
        )
        if entry is None:
            # Tone marks tell people apart (Trần Hà 陈河, Trần Hạ 陈夏): a
            # different Chinese name is a different person, not a spelling.
            entry = next(
                (
                    e for e in self._state.name_glossary
                    if fold_name(e["canonical"]) == folded
                    and (not cn or not e["cn"] or cn in e["cn"])
                ),
                None,
            )
        if entry is None:
            entry = {"canonical": canonical, "variants": [], "cn": [], "pinyin": []}
            self._state.name_glossary.append(entry)

        def _add(value: str | None, key: str) -> None:
            item = (value or "").strip()
            if not item or item == entry["canonical"] or item in entry[key]:
                return
            entry[key].append(item)

        _add(cn, "cn")
        _add(pinyin, "pinyin")
        _add(variant, "variants")
        # A differently-spelled canonical (diacritics!) becomes a variant of
        # the spelling we already committed to.
        if entry["canonical"] != canonical:
            _add(canonical, "variants")

    def canonical_name(self, name: str) -> str | None:
        """Canonical spelling of ``name``, or ``None`` when it is Chinese/
        pinyin with no known mapping (the caller should park it as pending).

        Pure — records nothing; merge/sanitize pass ``park=True`` internally.
        """
        with self._lock:
            return self._resolve_locked(name, park=False)

    def _resolve_locked(self, name: str, park: bool = True) -> str | None:
        value = (name or "").strip()
        if not value:
            return None
        if value in self._state.name_whitelist:
            return value

        if any(e["canonical"] == value for e in self._state.name_glossary):
            return value                     # exact before "same without marks"
        folded = fold_name(value)
        for entry in self._state.name_glossary:
            surfaces = (
                [entry["canonical"]]
                + entry["variants"]
                + entry["cn"]
                + entry["pinyin"]
            )
            for surface in surfaces:
                if surface == value or (surface and fold_name(surface) == folded):
                    return entry["canonical"]

        # Chinese/pinyin with no glossary hit never becomes (or stays) a key —
        # a legacy dictionary full of such keys is exactly what sanitize fixes.
        if has_cjk(value):
            if park:
                self._pending_names.setdefault(value, "unmapped_chinese")
            return None
        if self._pinyin_suspicious_locked(value):
            if park:
                self._pending_names.setdefault(value, "pinyin")
            return None

        if value in self._state.characters:
            return value
        for key in self._state.characters:
            if fold_name(key) == folded:
                return key
        return value

    def _known_vn_tokens_locked(self) -> tuple[set[str], set[str]]:
        """Tokens and folded forms of every *sanctioned* Vietnamese name.

        Wrong spellings (variants) deliberately don't count: their tokens are
        exactly the ones that should still be flagged."""
        tokens: set[str] = set()
        folded: set[str] = {fold_name(key) for key in self._state.characters}
        for key in self._state.characters:
            tokens.update(fold_name(key).split())
        for entry in self._state.name_glossary:
            folded.add(fold_name(entry["canonical"]))
            tokens.update(fold_name(entry["canonical"]).split())
        for white in self._state.name_whitelist:
            folded.add(fold_name(white))
            folded.add((white or "").lower())
            tokens.update(fold_name(white).split())
        return tokens, folded

    def _pinyin_suspicious_locked(self, value: str) -> bool:
        """Is this Latin name probably pinyin/romanised Chinese?

        True when *every* token is a pinyin syllable (``Bai Qing Xia``) — the
        conservative test — or when, on top of any Vietnamese-looking tokens,
        it carries a pinyin syllable that no Vietnamese spelling can use
        (``Anh Qiu``: ``Qiu`` never occurs in a Vietnamese spelling, while
        ``Hai``/``Quan`` do).

        A lone *weak* syllable — one spelled exactly like an ordinary
        Vietnamese syllable (``sa``, ``ca``, ``ma``) — is not evidence at
        all: ``Gia Sa`` (王家沙) and ``Ca Sinh`` (蔡生) are Hán-Việt, not
        pinyin, and flagging them sends the retry loop a correction that
        rewrites a shop into a monk's robe (``cà sa``).
        """
        text = (value or "").strip()
        if not text or has_cjk(text):
            return False
        tokens = text.split()
        if not tokens or len(tokens) > 4:
            return False
        if not all(tok.isascii() and tok.isalpha() for tok in tokens):
            return False                      # mixed script → Chinese path
        pinyin_hits = [
            tok for tok in tokens if tok.lower() in _PINYIN_SYLLABLES
        ]
        if not pinyin_hits:
            return False
        if len(pinyin_hits) == len(tokens):
            return True
        strong_hits = [
            tok for tok in pinyin_hits if tok.lower() not in _VN_COMMON_PINYIN
        ]
        if not strong_hits:
            return False
        known_tokens, _ = self._known_vn_tokens_locked()
        return any(tok.lower() not in known_tokens for tok in strong_hits)

    def _resolve_target_locked(self, target: str) -> str | None:
        """Resolve one addressee; ``"A, B"`` composites resolve part by part."""
        value = (target or "").strip()
        if not value:
            return None
        if "," in value:
            parts = [part.strip() for part in value.split(",") if part.strip()]
            mapped = [self._resolve_locked(part) for part in parts]
            if not parts or any(item is None for item in mapped):
                return None
            return ", ".join(mapped)
        return self._resolve_locked(value)

    def add_pending(self, name: str, reason: str = "pinyin") -> None:
        value = (name or "").strip()
        if not value or value in self._state.name_whitelist:
            return
        with self._lock:
            self._pending_names.setdefault(value, reason)

    def drop_pending(self, name: str) -> None:
        """Forget a name from the repair queue — it is mapped now."""
        value = (name or "").strip()
        if not value:
            return
        with self._lock:
            self._pending_names.pop(value, None)

    def apply_repair(self, output: str) -> dict[str, str]:
        """Consume a name-repair reply: seed glossary groups, whitelist the
        forms the model said to keep, clear them from pending.

        Returns the applicable corrections ``{bad_form: canonical}`` so the
        retry prompt can show them inline."""
        mappings, keep = parse_repair_output(output)
        fixes: dict[str, str] = {}
        with self._lock:
            for form, chinese, vietnamese in mappings:
                if not vietnamese:
                    continue
                self._add_glossary_entry_locked(
                    vietnamese,
                    cn=chinese if chinese and has_cjk(chinese) else None,
                    pinyin=form if not has_cjk(form) else None,
                    variant=form if has_cjk(form) else None,
                )
                self._pending_names.pop(form, None)
                if form != vietnamese:
                    fixes[form] = vietnamese
            for form in keep:
                if form and form not in self._state.name_whitelist:
                    self._state.name_whitelist.append(form)
                self._pending_names.pop(form, None)
        if fixes or keep:
            logging.info(
                "Name repair applied: %d corrections, %d kept as-is",
                len(fixes), len(keep),
            )
        return fixes

    @staticmethod
    def _glossary_pairs(text: str) -> list[tuple[str, str]]:
        """``1) Characters: 白清夏=Bạch Thanh Hạ, …`` → ``[(source, vietnamese)]``."""
        pairs: list[tuple[str, str]] = []
        for line in text.splitlines():
            stripped = line.strip()
            low = stripped.lower()
            if not (low.startswith("1)") or low.startswith("characters")):
                continue
            part = stripped.split(":", 1)[-1] if ":" in stripped else stripped
            part = re.sub(r"^[\d\)]+\s*", "", part).strip()
            for item in re.split(r"[,;]", part):
                item = item.strip()
                if "=" not in item:
                    continue
                source, vietnamese = split_name_pair(item)
                if source and vietnamese and source != vietnamese:
                    pairs.append((source, vietnamese))
        return pairs

    def glossary_text(self, source_text: str, budget: int | None = None) -> str:
        """``NAME GLOSSARY`` block listing only the Chinese forms that occur
        in this chapter's source — a substring scan, no extra LLM call."""
        if not source_text:
            return ""
        with self._lock:
            pairs: list[tuple[str, str]] = []
            for entry in self._state.name_glossary:
                canonical = entry["canonical"]
                # Role labels the legacy maps carried over (学生 = học sinh,
                # 我 = tôi) are translation hints, not names: emitting them
                # would fill the block with common words and push real names
                # past the budget.  A name — even "cô Trương" — always has a
                # capitalised token.
                if not any(tok[:1].isupper() for tok in canonical.split()):
                    continue
                hit = next(
                    (cn for cn in entry["cn"] if cn and cn in source_text), None
                )
                if hit:
                    pairs.append((hit, canonical))
            if not pairs:
                return ""
            head = (
                "NAME GLOSSARY (Chinese source -> write the Vietnamese form exactly, "
                "never pinyin):"
            )
            if budget is not None and len(head) + 2 > budget:
                return ""                       # no room for a useful block
            lines = [head]
            used = len(head) + 1
            for source, vietnamese in pairs:
                piece = f"  {source} = {vietnamese}"
                size = len(piece) + 1
                if budget is not None and used + size > budget:
                    break
                lines.append(piece)
                used += size
        return "\n".join(lines)

    def pinyin_fixes(self, names: list[str]) -> dict[str, str]:
        """Known correction for each pinyin/variant form (``{bad: canonical}``)."""
        fixes: dict[str, str] = {}
        if not names:
            return fixes
        with self._lock:
            for name in names:
                value = (name or "").strip()
                if not value:
                    continue
                for entry in self._state.name_glossary:
                    surfaces = entry["pinyin"] + entry["variants"]
                    if value in surfaces:
                        fixes[value] = entry["canonical"]
                        break
        return fixes

    def detect_pinyin_names(self, text: str) -> list[str]:
        """Latin name-like runs in a translation that look like pinyin, plus
        mixed-script garble (CJK left glued to or ahead of the romanized
        reading: "江 biệt", "Thẩm梨初").

        A run is suspicious when it is 2-3 capitalized ASCII words, is not a
        known Vietnamese name (dictionary, canonical, whitelist), and carries
        at least one pinyin syllable that no known name uses — which is what
        separates 'Anh Qiu' (leak) from 'Dinh Van Quan' (Vietnamese without
        diacritics).  Mixed-script runs cannot come from the source text and
        are flagged as-is for the repair pass."""
        if not text:
            return []
        with self._lock:
            _, known_folded = self._known_vn_tokens_locked()
            found: list[str] = []
            seen: set[str] = set()
            for match in _NAME_CANDIDATE_RE.finditer(text):
                candidate = match.group(0)
                if candidate in seen:
                    continue
                seen.add(candidate)
                if fold_name(candidate) in known_folded or candidate in known_folded:
                    continue                    # a sanctioned Vietnamese name
                tokens = candidate.split()
                if not 2 <= len(tokens) <= 3:
                    continue
                if self._pinyin_suspicious_locked(candidate):
                    found.append(candidate)
            for match in _MIXED_GARBLE_RE.finditer(text):
                candidate = match.group(0)
                start = match.start()
                if (
                    start > 0
                    and text[start - 1].isdigit()
                    and _CJK_RE.match(candidate)
                ):
                    continue                    # kept 第N章 numbering, no name
                if candidate in seen:
                    continue
                seen.add(candidate)
                if fold_name(candidate) in known_folded or candidate in known_folded:
                    continue                    # kept / whitelisted as-is
                found.append(candidate)
        return found

    def mapping(self) -> dict[str, str]:
        """Surface form → canonical spelling, for normalising a written EPUB.
        Pure Chinese surfaces are excluded: the source title/text is never
        touched.  Mixed-script garble ("Thẩm梨初") is unique to translated
        text and maps like any other variant.  Word-shaped surfaces that
        collide with ordinary prose ("Hai", "Cố") are excluded as well —
        see :func:`_risky_as_surface` — and so are surfaces sitting inside
        a known name ("Giang" inside "Giang Du"), which would rewrite the
        name itself into a duplicated form — see
        :func:`_inside_known_name`."""
        with self._lock:
            out: dict[str, str] = {}
            # every name we know: canonicals plus character keys; a surface
            # inside one of them would grow that name on each normalise pass
            known_names = [e["canonical"] for e in self._state.name_glossary]
            canonicals = set(known_names)
            known_names += list(self._state.characters)
            for entry in self._state.name_glossary:
                canonical = entry["canonical"]
                if not _safe_to_rewrite(canonical):
                    continue
                for surface in entry["variants"] + entry["pinyin"]:
                    if not surface or surface in canonicals:
                        continue
                    if has_cjk(surface):
                        # mixed-script garble is safe to rewrite; pure Chinese
                        # (source title/text) never is
                        if not _LATIN_RE.search(surface):
                            continue
                    elif not _safe_to_rewrite(surface):
                        # a lowercase-initial surface ("anh Thu") is a common
                        # phrase as much as a name, and a case-only difference
                        # ("Đạo trưởng" -> "đạo trưởng") would lowercase text
                        # that is simply starting a sentence — rewriting either
                        # would corrupt ordinary prose.
                        continue
                    if surface.lower() == canonical.lower():
                        continue
                    if _risky_as_surface(surface):
                        logging.debug(
                            "mapping(): skipping prose-colliding surface %r "
                            "for %r", surface, canonical
                        )
                        continue
                    if _inside_known_name(surface, known_names):
                        logging.debug(
                            "mapping(): skipping surface %r for %r — it sits "
                            "inside a known name and would duplicate it",
                            surface, canonical,
                        )
                        continue
                    out[surface] = canonical
            canonical_by_fold = {
                fold_name(entry["canonical"]): entry["canonical"]
                for entry in self._state.name_glossary
            }
            for key in self._state.characters:
                canonical = canonical_by_fold.get(fold_name(key))
                if not canonical or key in canonicals:
                    continue
                if has_cjk(key):
                    # mixed-script key ("裴 Duật") -> same rule as variants
                    if not _LATIN_RE.search(key):
                        continue
                elif not _safe_to_rewrite(key):
                    continue
                if not _safe_to_rewrite(canonical):
                    continue
                if key.lower() == canonical.lower():
                    continue
                if _risky_as_surface(key):
                    logging.debug(
                        "mapping(): skipping prose-colliding character key %r "
                        "for %r", key, canonical
                    )
                    continue
                if _inside_known_name(key, known_names):
                    logging.debug(
                        "mapping(): skipping character key %r for %r — it "
                        "sits inside a known name and would duplicate it",
                        key, canonical,
                    )
                    continue
                out[key] = canonical
        return out

    def sanitize(self) -> dict:
        """Canonicalise every stored name in place: fold variants onto their
        glossary canonical (recording the rename as a variant so the EPUB
        normaliser applies the same fix), park unmappable Chinese/pinyin
        names instead of keeping them as keys, and make sure every addressee
        is a dictionary key — a dangling target gets scoped out of the prompt
        and its rule silently disappears."""
        stats = {
            "renamed": 0,
            "pending": 0,
            "targets_fixed": 0,
            "targets_dropped": 0,
            "aliases_cleaned": 0,
            "narration_fixed": 0,
            "relations_fixed": 0,
            "relations_dropped": 0,
        }
        with self._lock:
            # 1) keys → canonical spelling (or park).  A key that only differs
            #    by diacritics from another key is left for step 2 so the
            #    rename still records a variant the EPUB pass can apply.
            sibling_folds: dict[str, int] = {}
            for key in self._state.characters:
                sibling_folds[fold_name(key)] = sibling_folds.get(fold_name(key), 0) + 1
            for key in list(self._state.characters):
                resolved = self._resolve_locked(key, park=False)
                if resolved is None:
                    if sibling_folds.get(fold_name(key), 0) > 1:
                        continue                # dedupe in step 2 below
                    reason = (
                        "pinyin"
                        if self._pinyin_suspicious_locked(key)
                        else "unmapped_chinese"
                    )
                    self._pending_names.setdefault(key, reason)
                    del self._state.characters[key]
                    stats["pending"] += 1
                    continue
                if resolved == key:
                    continue
                self._add_glossary_entry_locked(resolved, variant=key)
                self._merge_entry_locked(key, resolved)
                stats["renamed"] += 1

            # 2) keys that only differ by diacritics/spacing but are not yet
            #    covered by the glossary
            canonicals = {g["canonical"] for g in self._state.name_glossary}
            groups: dict[str, list[str]] = {}
            for key in self._state.characters:
                groups.setdefault(fold_name(key), []).append(key)
            for folded, keys in groups.items():
                if len(keys) < 2:
                    continue
                gloss = next(
                    (
                        g for g in self._state.name_glossary
                        if fold_name(g["canonical"]) == folded
                    ),
                    None,
                )
                canonical = (
                    gloss["canonical"]
                    if gloss is not None
                    else max(
                        keys, key=lambda k: self._state.characters[k].last_seen
                    )
                )
                for key in keys:
                    if key == canonical or key in canonicals:
                        continue
                    self._add_glossary_entry_locked(canonical, variant=key)
                    self._merge_entry_locked(key, canonical)
                    stats["renamed"] += 1

            # 3) aliases that are still Chinese/pinyin
            for key, entry in list(self._state.characters.items()):
                cleaned: list[str] = []
                for alias in entry.names:
                    if has_cjk(alias) or self._pinyin_suspicious_locked(alias):
                        resolved = self._resolve_locked(alias, park=False)
                        if resolved is None:
                            self._pending_names.setdefault(alias, "unmapped_alias")
                            stats["aliases_cleaned"] += 1
                            continue
                        alias = resolved
                    if alias != key and alias not in cleaned:
                        cleaned.append(alias)
                    elif alias == key:
                        stats["aliases_cleaned"] += 1
                entry.names = cleaned

            # 4) addressee targets: rewrite what we know, park what we don't,
            #    and materialise bare keys so scoped prompts keep the rule.
            for key, entry in list(self._state.characters.items()):
                for target in list(entry.calls):
                    resolved = self._resolve_target_locked(target)
                    if resolved is None:
                        # unmappable addressee (Chinese/pinyin with no
                        # mapping) — it is parked by the resolver itself
                        del entry.calls[target]
                        stats["targets_dropped"] += 1
                        continue
                    if resolved != target:
                        if resolved not in entry.calls:
                            entry.calls[resolved] = entry.calls.pop(target)
                        else:
                            del entry.calls[target]
                        stats["targets_fixed"] += 1
                    if "," not in resolved and resolved not in self._state.characters:
                        self._state.characters[resolved] = CharacterEntry()
                        stats["targets_fixed"] += 1

            # 5) narration keys follow the same rules
            for ctx in list(self._state.narration_defaults):
                resolved = self._resolve_locked(ctx, park=False)
                if resolved is None:
                    del self._state.narration_defaults[ctx]
                    stats["narration_fixed"] += 1
                elif resolved != ctx:
                    self._state.narration_defaults[resolved] = (
                        self._state.narration_defaults.pop(ctx)
                    )
                    stats["narration_fixed"] += 1

            # 6) relationship targets: rewrite what we know, park what we don't,
            #    and materialise bare keys so scoped prompts keep the pair.
            for entry in list(self._state.characters.values()):
                for target in list(entry.relations):
                    resolved = self._resolve_target_locked(target)
                    if resolved is None:
                        del entry.relations[target]
                        stats["relations_dropped"] += 1
                        continue
                    if resolved != target:
                        if resolved not in entry.relations:
                            entry.relations[resolved] = entry.relations.pop(target)
                        else:
                            del entry.relations[target]
                        stats["relations_fixed"] += 1
                    if "," not in resolved and resolved not in self._state.characters:
                        self._state.characters[resolved] = CharacterEntry()
                        stats["relations_fixed"] += 1

        return stats

    def _merge_entry_locked(self, source: str, target: str) -> None:
        """Fold ``source``'s entry (and every reference to it) into ``target``."""
        if source == target:
            return
        src = self._state.characters.pop(source, None)
        dst = self._state.characters.setdefault(target, CharacterEntry())
        if src is not None:
            for alias in src.names:
                if alias != target and alias not in dst.names:
                    dst.names.append(alias)
            for other, form in src.calls.items():
                dst.calls.setdefault(other, form)
            for context, pronoun in src.pronouns.items():
                dst.pronouns.setdefault(context, pronoun)
            for other, info in src.relations.items():
                dst.relations.setdefault(other, info)
            if src.notes and not dst.notes:
                dst.notes = src.notes
            if src.last_seen > dst.last_seen:
                dst.last_seen = src.last_seen
        for entry in self._state.characters.values():
            if source in entry.calls:
                form = entry.calls.pop(source)
                entry.calls.setdefault(target, form)
            if source in entry.relations:
                info = entry.relations.pop(source)
                entry.relations.setdefault(target, info)
        if source in self._state.narration_defaults:
            self._state.narration_defaults.setdefault(
                target, self._state.narration_defaults.pop(source)
            )

    @staticmethod
    def _touch(entry: CharacterEntry, chapter_number: int | None) -> None:
        """Mark a character as active in ``chapter_number`` (recency sort)."""
        if chapter_number is None:
            return
        chapter = int(chapter_number)
        if chapter > entry.last_seen:
            entry.last_seen = chapter
