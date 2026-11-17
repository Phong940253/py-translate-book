# -*- coding: utf-8 -*-
"""Unit tests for tools/epub/migrate_names.py (explicit name migration).

Covers:
  MN-1 : map validation rejects CJK canonicals / pure-Chinese surfaces.
  MN-2 : counting is longest-first, so a doubled name is not double-counted
         by its shorter prefix.
  MN-3 : the zip rewrite touches text documents only, backs up the EPUB,
         preserves other entries and is idempotent.
  MN-4 : the per-book map files parse and target the canonical names.
  MN-5 : the new-book map collapses only the exact repeated surface, leaving
         other name variants (Giang Du Du Tích / Vi) untouched.
  MN-6 : dry-run counts go through the same rewriter as the apply, so
         word-boundary skips never make the plan over-promise.
"""
import importlib.util
import os
import shutil
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "epub", "migrate_names.py")
REAL_MAP = os.path.join(
    ROOT, "tools", "epub", "name_maps", "7425931583963548734.json"
)
NEW_MAP = os.path.join(
    ROOT, "tools", "epub", "name_maps", "7382902593690799166.json"
)

_spec = importlib.util.spec_from_file_location("migrate_names_tool", TOOL)
migrate_names = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migrate_names)

PAIRS = [
    ("Thẩm U Hữu Hữu", "Thẩm U"),
    ("Thẩm U Hữu Du", "Thẩm U"),
    ("Thẩm U Hữu", "Thẩm U"),
    ("Thẩm U Hữu Đằng Phi", "Thẩm Đằng Phi"),
    ("Lạc Thanh Hàn Thanh Hàn Thanh Hàn", "Lạc Thanh Hàn"),
    ("Lạc Thanh Hàn Thanh Hàn", "Lạc Thanh Hàn"),
    ("Lạc Thanh Hàn Vạn Thành", "Lạc Vạn Thành"),
]


def make_epub(path, docs):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", "<container/>")
        zf.writestr("EPUB/style.css", "p { color: red }")
        for name, text in docs.items():
            zf.writestr(name, text)


class MigrateNamesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="migrate-names-")
        self.epub = os.path.join(self.tmp, "book.epub")
        make_epub(self.epub, {
            "EPUB/chap_0001.xhtml":
                "<p>Thẩm U Hữu Hữu và Thẩm U Hữu Du.</p>",
            "EPUB/chap_0002.xhtml":
                "<p>Lạc Thanh Hàn Thanh Hàn Thanh Hàn gặp "
                "Thẩm U Hữu Đằng Phi.</p>",
            "EPUB/chap_0003.xhtml": "<p>Lạc Thanh Hàn Vạn Thành.</p>",
            "EPUB/nav.xhtml": "<a>Thẩm U Hữu Hữu</a>",
        })
        self.mapping = migrate_names.build_mapping(PAIRS)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read(self, name):
        with zipfile.ZipFile(self.epub) as zf:
            return zf.read(name).decode("utf-8")

    def test_rejects_cjk_canonical_and_pure_chinese_surface(self):
        for pairs in (
            [("Thẩm U Hữu", "沈悠")],
            [("沈悠", "Thẩm U")],
            [("Thẩm U", "Thẩm U")],
            [],
        ):
            with self.assertRaises(ValueError):
                migrate_names.build_mapping(pairs)

    def test_counts_are_longest_first(self):
        counts, documents = migrate_names.plan_counts(self.epub, self.mapping)
        self.assertEqual(counts["Thẩm U Hữu Hữu"], 2)   # chap1 + nav
        self.assertEqual(counts["Thẩm U Hữu Du"], 1)
        self.assertEqual(counts["Thẩm U Hữu"], 0)       # swallowed by longer
        self.assertEqual(counts["Thẩm U Hữu Đằng Phi"], 1)
        self.assertEqual(counts["Lạc Thanh Hàn Thanh Hàn Thanh Hàn"], 1)
        self.assertEqual(counts["Lạc Thanh Hàn Thanh Hàn"], 0)
        self.assertEqual(counts["Lạc Thanh Hàn Vạn Thành"], 1)
        self.assertEqual(sum(counts.values()), 6)
        self.assertEqual(documents, 4)

    def test_apply_rewrites_text_only_and_is_idempotent(self):
        total, backup = migrate_names.apply_to_zip(self.epub, self.mapping)
        self.assertEqual(total, 6)
        self.assertTrue(os.path.isfile(backup))

        self.assertEqual(self.read("EPUB/chap_0001.xhtml"),
                         "<p>Thẩm U và Thẩm U.</p>")
        self.assertEqual(self.read("EPUB/chap_0002.xhtml"),
                         "<p>Lạc Thanh Hàn gặp Thẩm Đằng Phi.</p>")
        self.assertEqual(self.read("EPUB/chap_0003.xhtml"),
                         "<p>Lạc Vạn Thành.</p>")
        self.assertEqual(self.read("EPUB/nav.xhtml"), "<a>Thẩm U</a>")
        self.assertEqual(self.read("EPUB/style.css"), "p { color: red }")
        with zipfile.ZipFile(self.epub) as zf:
            self.assertIsNone(zf.testzip())

        left, _ = migrate_names.plan_counts(self.epub, self.mapping)
        self.assertEqual(sum(left.values()), 0)

    def test_real_map_file_targets_canonical_names(self):
        pairs = migrate_names.load_map_file(REAL_MAP)
        mapping = migrate_names.build_mapping(pairs)
        self.assertEqual(mapping["Thẩm U Hữu Hữu"], "Thẩm U")
        self.assertEqual(mapping["Thẩm U Hữu"], "Thẩm U")
        self.assertEqual(mapping["Lạc Thanh Hàn Thanh Hàn"], "Lạc Thanh Hàn")
        self.assertEqual(mapping["Lạc Thanh Hàn Vạn Thành"], "Lạc Vạn Thành")
        self.assertEqual(mapping["Thẩm U Hữu Đằng Phi"], "Thẩm Đằng Phi")
        self.assertEqual(mapping["Trình Lâm Lâm Lâm"], "Trình Lâm Lâm")

    def test_new_book_map_only_collapses_exact_repetition(self):
        mapping = migrate_names.build_mapping(
            migrate_names.load_map_file(NEW_MAP)
        )
        self.assertEqual(mapping, {"Giang Du Du Du": "Giang Du"})
        text = (
            "<p>Giang Du Du Du gặp Giang Du Du Tích và "
            "Giang Du Du Vi.</p>"
        )
        new_text, count = migrate_names.normalize_names_in_html(
            text, mapping
        )
        self.assertEqual(count, 1)
        self.assertEqual(
            new_text,
            "<p>Giang Du gặp Giang Du Du Tích và Giang Du Du Vi.</p>",
        )


    def test_plan_counts_match_apply_with_word_boundaries(self):
        mapping = migrate_names.build_mapping([("An", "Án")])
        make_epub(self.epub, {
            "EPUB/chap_0001.xhtml": "<p>Anh gặp An ở An.</p>",
        })
        counts, _ = migrate_names.plan_counts(self.epub, mapping)
        self.assertEqual(counts["An"], 2)          # "Anh" never counted
        total, _ = migrate_names.apply_to_zip(self.epub, mapping)
        self.assertEqual(total, 2)
        self.assertEqual(
            self.read("EPUB/chap_0001.xhtml"),
            "<p>Anh gặp Án ở Án.</p>",
        )
        left, _ = migrate_names.plan_counts(self.epub, mapping)
        self.assertEqual(sum(left.values()), 0)


if __name__ == "__main__":
    unittest.main()
