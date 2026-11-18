"""Tests for tools/qa/strip_foreign_names.py.

The rules file of a book must never carry the cast of another book.  Before the
analysis prompt was fixed it did: the prompt showed a real-looking example pair
and the model copied it, so 白清夏 / 陆远秋 sat in the glossary of every book
translated since.  The tool removes them from the files that already exist.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools.qa.strip_foreign_names import clean, main  # noqa: E402


def sample_rules() -> dict:
    return {
        "characters": {
            "Trần Trứ": {
                "names": ["Bạch Thanh Hạ", "A Trứ"],
                "calls": {"Bạch Thanh Hạ": "em -> anh", "Huỳnh Bách Hàm": "mày -> tao"},
                "pronouns": {},
                "relations": {"Bạch Thanh Hạ": {"type": "bạn", "label": "bạn thân"}},
                "notes": "",
            },
            "Bạch Thanh Hạ": {"names": [], "calls": {}, "pronouns": {}, "relations": {}, "notes": ""},
            "Huỳnh Bách Hàm": {"names": [], "calls": {}, "pronouns": {}, "relations": {}, "notes": ""},
        },
        "name_glossary": [
            {"canonical": "Trần Trứ", "variants": [], "cn": ["陈着"], "pinyin": []},
            {"canonical": "Bạch Thanh Hạ", "variants": [], "cn": ["白清夏"], "pinyin": []},
            {"canonical": "Huỳnh Bách Hàm", "variants": ["白清夏 bạn"], "cn": ["黄柏涵"], "pinyin": []},
        ],
        "_chapter_analyses": {
            "11": "1) Characters: 白清夏=Bạch Thanh Hạ, 陈着=Trần Trứ\n2) Address rules:\n白清夏 -> 陈着: em -> anh\n陈着 -> 黄柏涵: mày -> tao",
            "12": "1) Characters: Bạch Thanh Hạ, Trần Trứ, Huỳnh Bách Hàm",
        },
        "_pending_names": {"白清夏": "unmapped_chinese", "黄柏涵": "unmapped_chinese"},
        "name_whitelist": ["Bạch Thanh Hạ", "老师"],
    }


class StripForeignNamesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, data: dict) -> str:
        path = os.path.join(self.dir, "book.rules.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        return path

    def _read(self, path: str) -> str:
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_the_foreign_name_leaves_every_section(self):
        path = self._write(sample_rules())
        self.assertEqual(main(["--names", "白清夏", path]), 0)
        raw = self._read(path)
        for surface in ("白清夏", "Bạch Thanh Hạ"):
            self.assertNotIn(surface, raw)

        data = json.loads(raw)
        canonicals = [e["canonical"] for e in data["name_glossary"]]
        self.assertIn("Trần Trứ", canonicals)
        self.assertNotIn("Bạch Thanh Hạ", canonicals)
        self.assertNotIn("Bạch Thanh Hạ", data["characters"])
        self.assertNotIn("白清夏", data["_pending_names"])
        self.assertNotIn("Bạch Thanh Hạ", data["name_whitelist"])

    def test_a_real_name_and_its_rules_survive(self):
        path = self._write(sample_rules())
        main(["--names", "白清夏", path])
        data = json.loads(self._read(path))

        entry = data["characters"]["Trần Trứ"]
        self.assertEqual(entry["calls"], {"Huỳnh Bách Hàm": "mày -> tao"})
        self.assertEqual(entry["relations"], {})
        self.assertEqual(entry["names"], ["A Trứ"])
        self.assertIn("陈着 -> 黄柏涵", data["_chapter_analyses"]["11"])
        self.assertIn("Huỳnh Bách Hàm", data["_chapter_analyses"]["12"])
        huynh = [e for e in data["name_glossary"] if e["canonical"] == "Huỳnh Bách Hàm"][0]
        self.assertEqual(huynh["cn"], ["黄柏涵"])
        self.assertEqual(huynh["variants"], [])

    def test_a_backup_is_written_before_the_change(self):
        path = self._write(sample_rules())
        main(["--names", "白清夏", path])
        backups = [n for n in os.listdir(self.dir) if ".bak-names-" in n]
        self.assertEqual(len(backups), 1)
        with open(os.path.join(self.dir, backups[0]), encoding="utf-8") as handle:
            self.assertIn("白清夏", handle.read())

    def test_dry_run_changes_nothing(self):
        data = sample_rules()
        path = self._write(data)
        before = self._read(path)
        main(["--names", "白清夏", "--dry-run", path])
        self.assertEqual(self._read(path), before)
        self.assertFalse([n for n in os.listdir(self.dir) if ".bak-" in n])

    def test_clean_reports_what_it_removed(self):
        report = clean(sample_rules(), {"白清夏"})
        self.assertEqual(report["glossary"], 1)
        self.assertEqual(report["characters"], 1)
        self.assertEqual(report["analyses"], 2)
        self.assertEqual(report["pending"], 1)
        self.assertEqual(report["whitelist"], 1)


if __name__ == "__main__":
    unittest.main()
