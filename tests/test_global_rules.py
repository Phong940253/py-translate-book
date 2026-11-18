"""Offline unit tests for pytb.global_rules + chapter-scoped prompts.

Covers:
  GR-1  : to_prompt_text keeps the documented shape (names / rules / tail).
  GR-2  : budget caps the prompt and the narration/fallback block survives it.
  GR-3  : scope (`only`) renders just those characters and only their rules —
          pairs whose addressee is outside the scope are noise for the chapter.
  GR-4  : an empty/unknown scope falls back to the budgeted full dictionary
          rather than an empty <CHAPTER_RULES> block.
  GR-5  : chars_in_analysis understands all three shapes the LLM emits.
  GR-6  : analyses are stored with a content hash and reused across restarts;
          old rules.json files (string keys, no hash, no last_seen) still load.
  GR-7  : Translator injects scoped rules within rules_prompt_max_chars and
          skips the analysis LLM call when the stored hash matches.
  GR-8  : section 5) Relationships lands in the owning character's entry
          (type + label), is rendered/scoped/budgeted in the prompt, survives a
          save/load round trip and keeps hand-edits winning.
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pytb.engines.base import TranslationEngine
from pytb.global_rules import (
    RELATION_HEAD,
    CharacterEntry,
    GlobalRulesManager,
)
from pytb.translator import Translator


CHAPTER_ANALYSIS = (
    "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
    "2) Address rules:\n"
    "Trần Trứ -> Hoàng Bách Hàm: tôi - anh\n"
    "Hoàng Bách Hàm -> Trần Trứ: em - tôi\n"
    "3) Narration\n"
    "Trần Trứ: hắn\n"
    "4) Default fallback: tôi - người khác"
)

CHAPTER_ANALYSIS_WITH_RELATIONS = CHAPTER_ANALYSIS + (
    "\n5) Relationships:\n"
    "Trần Trứ -> Hoàng Bách Hàm: người yêu: xưng anh/em\n"
    "Hoàng Bách Hàm -> Trần Trứ: thanh mai trúc mã\n"
)


def _manager(tmpdir, name="rules.json"):
    return GlobalRulesManager(path=os.path.join(tmpdir, name))


def _bump_mtime(path):
    """Force a visible mtime change — hand-edit detection is mtime based and
    a file rewritten twice inside the same clock tick looks untouched."""
    now = time.time()
    os.utime(path, (now, now + 5))


def _fill(mgr, count, calls_per_char=8):
    """A dictionary big enough that the budget has to bite."""
    for i in range(count):
        mgr.state.characters[f"Nhân vật {i:03d}"] = CharacterEntry(
            names=[f"Nhân vật {i:03d}"],
            calls={
                f"Đối phương {j}": f"tao - mày {'x' * 30} {j}" for j in range(calls_per_char)
            },
            last_seen=i,
        )
    mgr.state.narration_defaults = {"Nhân vật 000": "hắn"}
    mgr.state.fallback = "tôi - người khác"


class TestPromptRendering(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.mgr = _manager(self.tmp)
        self.mgr.merge_from_analysis(CHAPTER_ANALYSIS, chapter_number=10)

    def test_full_render_keeps_the_documented_shape(self):
        text = self.mgr.to_prompt_text()
        self.assertIn("Characters: Trần Trứ, Hoàng Bách Hàm", text)
        self.assertIn("Trần Trứ -> Hoàng Bách Hàm: tôi - anh", text)
        self.assertIn("Hoàng Bách Hàm -> Trần Trứ: em - tôi", text)
        self.assertIn("Narration defaults:", text)
        self.assertIn("Default fallback: tôi - người khác", text)

    def test_scope_renders_only_those_characters_and_their_pairs(self):
        both = self.mgr.to_prompt_text(only={"Trần Trứ", "Hoàng Bách Hàm"})
        self.assertIn("Trần Trứ -> Hoàng Bách Hàm", both)
        self.assertIn("Hoàng Bách Hàm -> Trần Trứ", both)

        one = self.mgr.to_prompt_text(only={"Trần Trứ"})
        self.assertIn("Characters: Trần Trứ", one)
        self.assertNotIn("Hoàng Bách Hàm ->", one)          # speaker out of scope
        self.assertNotIn("-> Hoàng Bách Hàm", one)          # addressee out of scope
        # the small tail never gets scoped away
        self.assertIn("Default fallback: tôi - người khác", one)

    def test_scope_accepts_a_composite_addressee(self):
        _fill(self.mgr, 2)
        self.mgr.state.characters["Nhân vật 000"].calls = {
            "Nhân vật 001, Hoàng Bách Hàm": "tao - anh em"
        }
        text = self.mgr.to_prompt_text(only={"Nhân vật 000", "Nhân vật 001"})
        self.assertIn("Nhân vật 001, Hoàng Bách Hàm: tao - anh em", text)

    def test_unknown_or_empty_scope_falls_back_to_the_full_dictionary(self):
        full = self.mgr.to_prompt_text()
        self.assertEqual(self.mgr.to_prompt_text(only=set()), full)
        self.assertEqual(self.mgr.to_prompt_text(only={"Không tồn tại"}), full)

    def test_budget_caps_the_prompt_and_keeps_the_tail(self):
        _fill(self.mgr, count=120)
        for budget in (4000, 12000, 20000):
            text = self.mgr.to_prompt_text(budget=budget)
            self.assertLessEqual(len(text), budget, f"budget {budget}")
            self.assertTrue(text.rstrip().endswith("tôi - người khác"), text[-80:])

    def test_budget_keeps_the_most_recent_characters_first(self):
        _fill(self.mgr, count=60)
        text = self.mgr.to_prompt_text(budget=400)
        self.assertLessEqual(len(text), 400)
        header = text.split("Address rules", 1)[0]
        self.assertIn("Nhân vật 059", header)
        self.assertNotIn("Nhân vật 000", header)

    def test_budget_smaller_than_the_tail_still_returns_the_tail(self):
        text = self.mgr.to_prompt_text(budget=10)
        self.assertIn("Default fallback: tôi - người khác", text)

    def test_render_is_deterministic(self):
        _fill(self.mgr, count=40)
        first = self.mgr.to_prompt_text(only={"Nhân vật 001", "Nhân vật 039"}, budget=3000)
        second = self.mgr.to_prompt_text(only={"Nhân vật 039", "Nhân vật 001"}, budget=3000)
        self.assertEqual(first, second)


class TestCharsInAnalysis(unittest.TestCase):
    def test_section_one_with_and_without_the_characters_label(self):
        labelled = "1) Characters: A, B, C"
        bare = "1) A, B, C"
        self.assertEqual(
            GlobalRulesManager.chars_in_analysis(labelled), {"A", "B", "C"}
        )
        self.assertEqual(GlobalRulesManager.chars_in_analysis(bare), {"A", "B", "C"})

    def test_bare_list_first_line(self):
        text = "Hoàng Bách Hàm, Trần Trứ, Cậu bé\nHoàng Bách Hàm -> Cậu bé: tao - mày"
        self.assertEqual(
            GlobalRulesManager.chars_in_analysis(text),
            {"Hoàng Bách Hàm", "Trần Trứ", "Cậu bé"},
        )

    def test_address_rules_yield_both_sides_and_drop_other_sections(self):
        self.assertEqual(
            GlobalRulesManager.chars_in_analysis(CHAPTER_ANALYSIS),
            {"Trần Trứ", "Hoàng Bách Hàm"},
        )

    def test_known_intersection_and_empty_input(self):
        self.assertEqual(
            GlobalRulesManager.chars_in_analysis(CHAPTER_ANALYSIS, known={"Trần Trứ"}),
            {"Trần Trứ"},
        )
        self.assertEqual(GlobalRulesManager.chars_in_analysis(""), set())

    def test_relationships_section_yields_names_but_never_the_header(self):
        found = GlobalRulesManager.chars_in_analysis(CHAPTER_ANALYSIS_WITH_RELATIONS)
        self.assertEqual(found, {"Trần Trứ", "Hoàng Bách Hàm"})
        self.assertNotIn("Relationships", found)


class TestAnalysisPersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_hash_gates_reuse_and_round_trips(self):
        mgr = _manager(self.tmp)
        mgr.merge_from_analysis(CHAPTER_ANALYSIS, chapter_number=5, content_hash="h1")
        mgr.save()
        self.assertTrue(mgr.has_analysis(5, "h1"))
        self.assertFalse(mgr.has_analysis(5, "h2"))     # chapter text changed
        self.assertFalse(mgr.has_analysis(6, "h1"))     # another chapter
        self.assertFalse(mgr.has_analysis(5, None))

        reloaded = _manager(self.tmp)
        reloaded.load()
        # JSON stringifies keys — lookups must still work after a restart
        self.assertEqual(reloaded.get_analysis(5), CHAPTER_ANALYSIS)
        self.assertTrue(reloaded.has_analysis(5, "h1"))

    def test_legacy_rules_json_still_loads(self):
        path = os.path.join(self.tmp, "rules.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "characters": {
                        "Trần Trứ": {
                            "names": ["Trần Trứ"],
                            "calls": {"Hoàng Bách Hàm": "tôi - anh"},
                            "pronouns": {},
                            "notes": "",
                        }
                    },
                    "narration_defaults": {},
                    "fallback": "tôi - người khác",
                    "version": 1,
                    "updated_at": "",
                    "_chapter_analyses": {"5": CHAPTER_ANALYSIS},
                },
                fh,
                ensure_ascii=False,
            )
        mgr = _manager(self.tmp)
        mgr.load()
        self.assertEqual(mgr.character_count, 1)
        self.assertEqual(mgr.get_analysis(5), CHAPTER_ANALYSIS)
        self.assertFalse(mgr.has_analysis(5, "anything"))  # no hash recorded yet
        self.assertIn("Trần Trứ", mgr.to_prompt_text())

    def test_last_seen_tracks_the_chapter_and_orders_by_recency(self):
        mgr = _manager(self.tmp)
        mgr.merge_from_analysis(CHAPTER_ANALYSIS, chapter_number=3)
        self.assertEqual(mgr.state.characters["Trần Trứ"].last_seen, 3)
        mgr.merge_from_analysis("1) Characters: Trần Trứ", chapter_number=9)
        self.assertEqual(mgr.state.characters["Trần Trứ"].last_seen, 9)
        # an older chapter must not move the clock backwards
        mgr.merge_from_analysis("1) Characters: Trần Trứ", chapter_number=2)
        self.assertEqual(mgr.state.characters["Trần Trứ"].last_seen, 9)


class TestRelations(unittest.TestCase):
    """GR-8: relationships share the character entry (merged schema)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "book.rules.json")
        self.mgr = GlobalRulesManager(self.path)
        self.mgr.merge_from_analysis(
            CHAPTER_ANALYSIS_WITH_RELATIONS, chapter_number=4, content_hash="h4"
        )

    def test_merge_lands_in_the_owning_character_entry(self):
        entry = self.mgr.state.characters["Trần Trứ"]
        self.assertEqual(
            entry.relations["Hoàng Bách Hàm"],
            {"type": "người yêu", "label": "người yêu: xưng anh/em",
             "chapter": 4, "source": "analysis"},
        )
        # "A -> B: kind" without a detail → type and label are the kind
        back = self.mgr.state.characters["Hoàng Bách Hàm"]
        self.assertEqual(
            back.relations["Trần Trứ"],
            {"type": "thanh mai trúc mã", "label": "thanh mai trúc mã",
             "chapter": 4, "source": "analysis"},
        )
        # addresses and relationships stay independent facts
        self.assertEqual(entry.calls["Hoàng Bách Hàm"], "tôi - anh")

    def test_relation_targets_outside_section_1_become_characters(self):
        mgr = _manager(self.tmp)
        mgr.merge_from_analysis(
            "1) Characters: Trần Trứ\n"
            "5) Relationships:\n"
            "Trần Trứ -> Tài xế: hàng xóm\n",
            chapter_number=2,
        )
        self.assertIn("Tài xế", mgr.state.characters)
        # …so the pair is not scoped out of a chapter that mentions both
        self.assertIn(
            "Tài xế",
            mgr.to_prompt_text(only={"Trần Trứ", "Tài xế"}),
        )

    def test_prompt_renders_the_relationship_section(self):
        text = self.mgr.to_prompt_text()
        self.assertIn(RELATION_HEAD, text)
        self.assertIn("Trần Trứ -> Hoàng Bách Hàm: người yêu: xưng anh/em", text)
        self.assertIn("Hoàng Bách Hàm -> Trần Trứ: thanh mai trúc mã", text)

    def test_prompt_scopes_out_a_pair_that_is_half_in_the_chapter(self):
        one = self.mgr.to_prompt_text(only={"Trần Trứ"})
        self.assertNotIn(RELATION_HEAD, one)
        both = self.mgr.to_prompt_text(only={"Trần Trứ", "Hoàng Bách Hàm"})
        self.assertIn(RELATION_HEAD, both)

    def test_budget_drops_the_relation_block_before_the_tail(self):
        _fill(self.mgr, count=60)
        text = self.mgr.to_prompt_text(budget=400)
        self.assertLessEqual(len(text), 400)
        self.assertNotIn(RELATION_HEAD, text)   # newest rules are the first cut
        self.assertIn("Default fallback: tôi - người khác", text)

    def test_a_later_chapter_updates_the_relationship(self):
        """A relationship evolves: bạn thân → người yêu → vợ. Latest wins."""
        self.mgr.merge_from_analysis(
            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
            "5) Relationships:\n"
            "Trần Trứ -> Hoàng Bách Hàm: vợ chồng\n",
            chapter_number=9,
        )
        entry = self.mgr.state.characters["Trần Trứ"]
        self.assertEqual(entry.relations["Hoàng Bách Hàm"]["type"], "vợ chồng")
        self.assertEqual(entry.relations["Hoàng Bách Hàm"]["chapter"], 9)
        self.assertIn("vợ chồng", self.mgr.to_prompt_text())

    def test_an_older_chapter_never_regresses_a_newer_relationship(self):
        """Re-analysing chapter 3 after chapter 9 must not undo the update."""
        self.mgr.merge_from_analysis(
            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
            "5) Relationships:\n"
            "Trần Trứ -> Hoàng Bách Hàm: vợ chồng\n",
            chapter_number=9,
        )
        self.mgr.merge_from_analysis(
            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
            "5) Relationships:\n"
            "Trần Trứ -> Hoàng Bách Hàm: bạn thân\n",
            chapter_number=3,
        )
        entry = self.mgr.state.characters["Trần Trứ"]
        self.assertEqual(entry.relations["Hoàng Bách Hàm"]["type"], "vợ chồng")
        self.assertEqual(entry.relations["Hoàng Bách Hàm"]["chapter"], 9)

    def test_a_hand_written_pair_is_never_overwritten_by_the_analysis(self):
        self.mgr.state.characters["Trần Trứ"].relations["Hoàng Bách Hàm"] = {
            "type": "vợ chồng", "label": "vợ chồng", "chapter": 0, "source": "user",
        }
        self.mgr.merge_from_analysis(
            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
            "5) Relationships:\n"
            "Trần Trứ -> Hoàng Bách Hàm: bạn thân\n",
            chapter_number=40,
        )
        entry = self.mgr.state.characters["Trần Trứ"]
        self.assertEqual(entry.relations["Hoàng Bách Hàm"]["type"], "vợ chồng")
        self.assertEqual(entry.relations["Hoàng Bách Hàm"]["source"], "user")

    def test_a_save_between_external_writes_keeps_the_merged_pairs(self):
        """Regression: the whole map was replaced by the disk copy on save.

        Another process (the WebUI server, a text editor) touching the file made
        `_refresh_user_fields_from_disk` adopt its older map wholesale, so a
        relation merged a moment earlier vanished — 0 pairs survived in every
        rules file on this machine.
        """
        self.mgr.save()
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["characters"]["Hoàng Bách Hàm"]["names"] = ["Bách Hàm"]
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        _bump_mtime(self.path)

        self.mgr.merge_from_analysis(
            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
            "5) Relationships:\n"
            "Trần Trứ -> Hoàng Bách Hàm: vợ chồng\n",
            chapter_number=12,
        )
        self.mgr.save()

        reloaded = GlobalRulesManager(self.path)
        reloaded.load()
        relation = reloaded.state.characters["Trần Trứ"].relations["Hoàng Bách Hàm"]
        self.assertEqual(relation["label"], "vợ chồng")
        self.assertEqual(relation["chapter"], 12)

    def test_a_legacy_file_dates_its_pairs_so_they_can_still_evolve(self):
        """Books already in progress: pairs without `source` are analysis facts.

        A file written before the `_relations_schema` key has no `source`/
        `chapter` on its pairs.  Treating them as hand edits would freeze every
        relationship of every book that is mid-translation, which is exactly the
        bug this change fixes.
        """
        legacy = {
            "characters": {
                "Trần Trứ": {
                    "names": [], "calls": {}, "pronouns": {},
                    "relations": {"Hoàng Bách Hàm": {"type": "bạn thân",
                                                     "label": "bạn thân"}},
                    "notes": "", "last_seen": 20,
                }
            },
            "name_glossary": [],
        }
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(legacy, fh, ensure_ascii=False)
        mgr = GlobalRulesManager(self.path)
        mgr.load()
        relation = mgr.state.characters["Trần Trứ"].relations["Hoàng Bách Hàm"]
        self.assertEqual(relation["source"], "analysis")
        self.assertEqual(relation["chapter"], 20)

        mgr.merge_from_analysis(
            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
            "5) Relationships:\n"
            "Trần Trứ -> Hoàng Bách Hàm: vợ chồng\n",
            chapter_number=30,
        )
        self.assertEqual(
            mgr.state.characters["Trần Trứ"].relations["Hoàng Bách Hàm"]["type"],
            "vợ chồng",
        )

    def test_a_newer_pair_written_by_another_process_is_adopted(self):
        self.mgr.save()
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["characters"]["Trần Trứ"]["relations"]["Hoàng Bách Hàm"] = {
            "type": "vợ chồng", "label": "vợ chồng", "chapter": 30, "source": "analysis",
        }
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        _bump_mtime(self.path)

        self.mgr.save()
        reloaded = GlobalRulesManager(self.path)
        reloaded.load()
        relation = reloaded.state.characters["Trần Trứ"].relations["Hoàng Bách Hàm"]
        self.assertEqual(relation["chapter"], 30)

    def test_round_trip_through_the_json_file(self):
        self.mgr.save()
        reloaded = GlobalRulesManager(self.path)
        reloaded.load()
        self.assertEqual(
            reloaded.state.characters["Trần Trứ"].relations["Hoàng Bách Hàm"],
            {"type": "người yêu", "label": "người yêu: xưng anh/em",
             "chapter": 4, "source": "analysis"},
        )
        # the file itself carries relations inside the character object
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertIn(
            "relations", data["characters"]["Trần Trứ"],
            "relations must be merged into characters, not stored top-level",
        )
        self.assertNotIn("relations", data)

    def test_hand_edited_relations_win_over_the_next_save(self):
        self.mgr.save()
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        chars = data["characters"]
        chars["Trần Trứ"]["relations"] = {
            "Hoàng Bách Hàm": "bạn thân",
            "Người lạ": {"type": "hàng xóm", "label": "hàng xóm cũ"},
        }
        chars["Tân Nhân Vật"] = {"names": [], "calls": {}, "pronouns": {},
                                 "relations": {"Trần Trứ": "con nuôi"},
                                 "notes": "", "last_seen": 0}
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        _bump_mtime(self.path)

        self.mgr.save()   # machine save must not revert the hand edits

        reloaded = GlobalRulesManager(self.path)
        reloaded.load()
        relations = reloaded.state.characters["Trần Trứ"].relations
        self.assertEqual(relations["Hoàng Bách Hàm"]["label"], "bạn thân")
        self.assertEqual(relations["Hoàng Bách Hàm"]["source"], "user")
        self.assertEqual(relations["Người lạ"]["type"], "hàng xóm")
        self.assertIn("Tân Nhân Vật", reloaded.state.characters)
        self.assertEqual(
            reloaded.state.characters["Tân Nhân Vật"].relations["Trần Trứ"]["type"],
            "con nuôi",
        )

    def test_sanitize_drops_unmappable_relation_targets_and_keeps_known_ones(self):
        self.mgr.state.characters["Trần Trứ"].relations["陈着"] = {
            "type": "người yêu", "label": "người yêu",
        }
        stats = self.mgr.sanitize()
        entry = self.mgr.state.characters["Trần Trứ"]
        self.assertNotIn("陈着", entry.relations)
        self.assertEqual(stats["relations_dropped"], 1)
        # a dangling (still unknown) target is materialised, not lost
        entry.relations["Người lạ"] = {"type": "hàng xóm", "label": "hàng xóm"}
        self.mgr.sanitize()
        self.assertIn("Người lạ", self.mgr.state.characters)

    def test_rename_moves_relationship_alongside_the_character(self):
        from names_tool import _rename_key, _rename_relations

        renamed = _manager(self.tmp)
        renamed.state.characters["Trần Trứ"] = CharacterEntry(
            relations={"Hoàng Bách Hàm": {"type": "người yêu", "label": "người yêu"}},
        )
        renamed.state.characters["Hoàng Bách Hàm"] = CharacterEntry(
            relations={"Trần Trứ": {"type": "người yêu", "label": "người yêu"}},
        )
        state = renamed.state
        self.assertTrue(_rename_key(state, "Trần Trứ", "Bạch Hạ"))
        # the owner's own pairs travelled with the entry…
        self.assertEqual(
            state.characters["Bạch Hạ"].relations["Hoàng Bách Hàm"]["type"],
            "người yêu",
        )
        # …and everyone else's relation *to* it was repointed
        self.assertEqual(_rename_relations(state, "Trần Trứ", "Bạch Hạ"), 1)
        self.assertEqual(
            state.characters["Hoàng Bách Hàm"].relations["Bạch Hạ"]["type"],
            "người yêu",
        )
        self.assertNotIn("Trần Trứ", state.characters["Hoàng Bách Hàm"].relations)


class AnalyzingEngine(TranslationEngine):
    """Engine that can analyse — records how often it was asked to."""
    def __init__(self):
        super().__init__(from_lang="ZH", to_lang="VI")
        self.analysis_calls = 0

    def translate(self, text):
        return text

    def analyze_chapter_consistency(self, excerpt):
        self.analysis_calls += 1
        return CHAPTER_ANALYSIS


class PlainEngine(TranslationEngine):
    """No consistency support at all."""

    def __init__(self):
        super().__init__(from_lang="ZH", to_lang="VI")

    def translate(self, text):
        return text


class RelationsEngine(AnalyzingEngine):
    """Analyses return a chapter that carries section 5) Relationships."""

    def analyze_chapter_consistency(self, excerpt):
        self.analysis_calls += 1
        return CHAPTER_ANALYSIS_WITH_RELATIONS


class TestChapterRulesPrompt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "book.rules.json")
        self.content = "<p>龙怜冬看着陈着。</p>" * 40

    def _translator(self, engine, **overrides):
        config = {
            "enabled": True,
            "rules_prompt_max_chars": 4000,
            "rules_filter_by_chapter": True,
        }
        config.update(overrides)
        return Translator(
            engine, consistency_config=config, global_rules_path=self.path
        )

    def test_injects_scoped_rules_within_the_budget(self):
        engine = AnalyzingEngine()
        rules = self._translator(engine)._analyze_chapter_consistency(
            self.content, chapter_number=7
        )
        self.assertEqual(engine.analysis_calls, 1)
        self.assertLessEqual(len(rules), 4000)
        self.assertIn("Trần Trứ", rules)
        self.assertIn("Default fallback: tôi - người khác", rules)

    def test_relations_reach_the_chapter_rules_prompt(self):
        rules = self._translator(RelationsEngine())._analyze_chapter_consistency(
            self.content, chapter_number=7
        )
        self.assertIn(RELATION_HEAD, rules)
        self.assertIn("Trần Trứ -> Hoàng Bách Hàm: người yêu: xưng anh/em", rules)
        # …and they are persisted inside the character entry of the rules file
        with open(self.path, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(
            saved["characters"]["Trần Trứ"]["relations"]["Hoàng Bách Hàm"]["type"],
            "người yêu",
        )

    def test_second_run_reuses_the_stored_analysis(self):
        first = AnalyzingEngine()
        text_first = self._translator(first)._analyze_chapter_consistency(
            self.content, chapter_number=7
        )

        # a fresh Translator = a restarted job: same rules file, same chapter
        second = AnalyzingEngine()
        text_second = self._translator(second)._analyze_chapter_consistency(
            self.content, chapter_number=7
        )
        self.assertEqual(second.analysis_calls, 0, "stored analysis must be reused")
        self.assertEqual(text_first, text_second)

    def test_changed_chapter_text_triggers_a_new_analysis(self):
        self._translator(AnalyzingEngine())._analyze_chapter_consistency(
            self.content, chapter_number=7
        )
        engine = AnalyzingEngine()
        self._translator(engine)._analyze_chapter_consistency(
            self.content + "<p>khác</p>", chapter_number=7
        )
        self.assertEqual(engine.analysis_calls, 1)

    def test_engine_without_analysis_still_gets_the_rules(self):
        self._translator(AnalyzingEngine())._analyze_chapter_consistency(
            self.content, chapter_number=7
        )
        rules = self._translator(PlainEngine())._analyze_chapter_consistency(
            self.content, chapter_number=7
        )
        self.assertIn("Trần Trứ", rules)   # used to return ""

    def test_filter_can_be_turned_off(self):
        engine = AnalyzingEngine()
        rules = self._translator(engine, rules_filter_by_chapter=False)._analyze_chapter_consistency(
            self.content, chapter_number=7
        )
        self.assertIn("Characters:", rules)
        self.assertLessEqual(len(rules), 4000)

    def test_disabled_consistency_returns_nothing(self):
        engine = AnalyzingEngine()
        translator = Translator(
            engine,
            consistency_config={"enabled": False},
            global_rules_path=self.path,
        )
        self.assertEqual(translator._analyze_chapter_consistency(self.content, 7), "")
        self.assertEqual(engine.analysis_calls, 0)


class AnalysisNameFilterTest(unittest.TestCase):
    """GR-9: a name the chapter never mentions never reaches the glossary.

    The analysis prompt shows an example pair to fix the output form.  A model
    that copies it verbatim plants that "character" in the glossary, and from
    then on the glossary is handed back to the model as an established name —
    so the invented pair reappears in every chapter and in every other book
    translated with the same rules file.  The chapter text is the only source
    of truth: a Chinese name that is not in it is dropped.
    """

    CHAPTER = "陈着看了黄柏涵一眼，宋时微在门口。"

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "book.rules.json")
        self.manager = GlobalRulesManager(self.path)

    def tearDown(self):
        del self.manager
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_copied_example_name_never_becomes_a_character(self):
        analysis = (
            "1) Characters: 白清夏=Bạch Thanh Hạ, 陆远秋=Lục Viễn Thu, "
            "陈着=Trần Trứ\n"
            "2) Address rules:\n"
            "白清夏 -> 陆远秋: mày -> tao\n"
            "陈着 -> 黄柏涵: mày -> tao\n"
            "3) Narration/inner monologue defaults: tôi / cậu\n"
        )
        self.manager.merge_from_analysis(analysis, 11, source_text=self.CHAPTER)

        glossary = json.dumps(self.manager.glossary, ensure_ascii=False)
        self.assertIn("Trần Trứ", glossary)
        self.assertNotIn("Bạch Thanh Hạ", glossary)
        self.assertNotIn("Lục Viễn Thu", glossary)
        self.assertNotIn("白清夏", self.manager.pending)
        self.assertNotIn("陆远秋", self.manager.pending)

    def test_the_stored_analysis_is_cleaned_too(self):
        analysis = (
            "1) Characters: 白清夏=Bạch Thanh Hạ, 陈着=Trần Trứ\n"
            "2) Address rules:\n"
            "白清夏 -> 陈着: em -> anh\n"
        )
        self.manager.merge_from_analysis(analysis, 12, source_text=self.CHAPTER)
        stored = self.manager.get_analysis(12)
        self.assertNotIn("白清夏", stored)
        self.assertNotIn("Bạch Thanh Hạ", stored)
        self.assertIn("陈着=Trần Trứ", stored)

    def test_a_real_name_next_to_the_template_survives(self):
        analysis = "1) Characters: 白清夏=Bạch Thanh Hạ, 黄柏涵=Hoàng Bách Hàm\n"
        self.manager.merge_from_analysis(analysis, 5, source_text=self.CHAPTER)
        stored = self.manager.get_analysis(5)
        self.assertIn("黄柏涵=Hoàng Bách Hàm", stored)
        self.assertNotIn("白清夏", stored)

    def test_without_source_text_nothing_is_dropped(self):
        analysis = "1) Characters: 白清夏=Bạch Thanh Hạ\n"
        self.manager.merge_from_analysis(analysis, 5)
        self.assertIn("Bạch Thanh Hạ", json.dumps(self.manager.glossary, ensure_ascii=False))

    def test_the_analysis_prompt_does_not_offer_a_real_book_name(self):
        prompt = TranslationEngine.chapter_consistency_prompt(None, "陈着看着黄柏涵。")
        self.assertNotIn("白清夏", prompt)
        self.assertNotIn("陆远秋", prompt)
        self.assertIn("王小明=Vương Tiểu Minh", prompt)
        self.assertIn("do NOT copy it", prompt)

    def test_the_repair_prompt_does_not_offer_a_real_book_name(self):
        prompt = TranslationEngine.name_repair_prompt(None, ["Chen Zhao"], "陈着")
        self.assertNotIn("白清夏", prompt)
        self.assertIn("Wang Xiao Ming", prompt)


if __name__ == "__main__":
    unittest.main()
