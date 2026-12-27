"""The shared checkpoint helpers: which chapters count as translated."""

import json
import os
import tempfile
import unittest

from pytb.checkpoint import chapter_done, checkpoint_info, done_ranges, merge_ranges
from tools.maintenance.names_tool import merge_group


class TestDoneRanges(unittest.TestCase):
    def test_ranges_are_merged_and_bad_pairs_skipped(self):
        self.assertEqual(
            merge_ranges([[5, 6], [1, 2], [3, 3], [9, 8], "x", [None, 1]]),
            [[1, 3], [5, 6]],
        )

    def test_an_old_file_vouches_from_its_own_start(self):
        self.assertEqual(
            done_ranges({"from_chapter": 5, "last_completed_chapter": 6}), [[5, 6]])

    def test_a_hand_lowered_mark_cuts_the_ranges(self):
        data = {"done_ranges": [[1, 4], [8, 9]], "last_completed_chapter": 3}
        self.assertEqual(done_ranges(data), [[1, 3]])

    def test_a_gap_is_not_done(self):
        with tempfile.TemporaryDirectory() as folder:
            book = os.path.join(folder, "b.epub")
            with open(book + ".checkpoint.json", "w", encoding="utf-8") as handle:
                json.dump({"done_ranges": [[1, 2], [5, 6]],
                           "last_completed_chapter": 6}, handle)
            info = checkpoint_info(book)
        self.assertEqual([n for n in range(1, 8) if chapter_done(info, n)], [1, 2, 5, 6])
        self.assertFalse(chapter_done(None, 1))


class TestNamesToolMerge(unittest.TestCase):
    def test_two_people_differing_by_tone_marks_stay_apart(self):
        glossary = []
        merge_group(glossary, {"canonical": "Trần Hà", "cn": ["陈河"]})
        merge_group(glossary, {"canonical": "Trần Hạ", "cn": ["陈夏"]})
        self.assertEqual([e["canonical"] for e in glossary], ["Trần Hà", "Trần Hạ"])


if __name__ == "__main__":
    unittest.main()
