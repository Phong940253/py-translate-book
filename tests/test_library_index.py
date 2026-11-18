"""Library index: incremental scan, filters, detail, collections.

The index replaced an in-memory build that re-parsed every EPUB and re-read
every checkpoint on each invalidated request (33 s cold on the real library,
and every finished chapter invalidated it again). These tests pin the properties
that make the replacement worth it: a rescan of unchanged files does no EPUB
work, the filters/sort/paging happen in SQL-free Python over rows, and a broken
or deleted book never breaks the list.
"""

import json
import os
import shutil
import tempfile
import time
import unittest

from ebooklib import epub

from webui import library_db
from webui import books as book_store


def make_epub(path, title, chapters=3, language="en"):
    book = epub.EpubBook()
    book.set_identifier(f"id-{title}")
    book.set_title(title)
    book.set_language(language)
    book.add_author("Someone")
    items = []
    for index in range(1, chapters + 1):
        chapter = epub.EpubHtml(title=f"C{index}", file_name=f"ch{index}.xhtml", lang=language)
        chapter.content = f"<html><body><p>{title} chapter {index} text here.</p></body></html>"
        book.add_item(chapter)
        items.append(chapter)
    book.toc = items
    book.spine = ["nav"] + items
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(path, book, {})


class LibraryIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lib-index-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.books_dir = os.path.join(self.tmp, "books")
        os.makedirs(self.books_dir)
        self.source = os.path.join(self.books_dir, "Alpha.epub")
        make_epub(self.source, "Alpha", chapters=3)
        self.index = library_db.LibraryIndex(
            os.path.join(self.tmp, "library.sqlite3"),
            [self.books_dir],
            tts_db=None,
        )
        self.addCleanup(self.index.close)

    # -- scan ---------------------------------------------------------
    def test_scan_indexes_metadata_and_chapters(self):
        result = self.index.scan()
        self.assertEqual(result["files"], 1)
        self.assertEqual(result["changed"], 1)
        cards = self.index.groups()
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["title"], "Alpha")
        self.assertEqual(card["rank"], "untranslated")
        # ``iter_chapters`` counts the nav document too, exactly like
        # ``books.chapter_count`` and the reader do.
        self.assertEqual(card["entries"][0]["chapters"], 4)
        self.assertEqual(card["entries"][0]["author"], "Someone")

    def test_rescan_of_unchanged_files_does_no_epub_work(self):
        self.index.scan()
        # Any EPUB read would fail loudly: the file is now unreadable.
        os.chmod(self.source, 0o444)
        original = book_store.epub_facts
        calls = []

        def exploding(path):
            calls.append(path)
            raise AssertionError("unchanged file was re-parsed")

        book_store.epub_facts = exploding
        try:
            result = self.index.scan()
        finally:
            book_store.epub_facts = original
        self.assertEqual(calls, [])
        self.assertEqual(result["changed"], 0)
        self.assertEqual(len(self.index.groups()), 1)

    def test_a_changed_file_is_reindexed(self):
        self.index.scan()
        os.remove(self.source)
        make_epub(self.source, "Alpha renamed", chapters=5)
        result = self.index.scan()
        self.assertEqual(result["changed"], 1)
        card = self.index.groups()[0]
        self.assertEqual(card["title"], "Alpha renamed")
        self.assertEqual(card["entries"][0]["chapters"], 6)

    def test_a_deleted_file_leaves_the_list(self):
        self.index.scan()
        os.remove(self.source)
        self.index.scan()
        self.assertEqual(self.index.groups(), [])

    # -- classification -----------------------------------------------
    def test_checkpoint_marks_an_output_translated(self):
        out = os.path.join(self.books_dir, "Alpha-dich.epub")
        make_epub(out, "Alpha", chapters=3)
        with open(out + ".checkpoint.json", "w", encoding="utf-8") as handle:
            json.dump({
                "input": self.source,
                "output": out,
                "last_completed_chapter": 2,
                "to_chapter": 3,
                "completed": False,
            }, handle)
        self.index.scan()
        cards = self.index.groups()
        self.assertEqual(len(cards), 1, "source and output share one card")
        card = cards[0]
        self.assertEqual(card["rank"], "partial")
        self.assertEqual(card["best"]["name"], "Alpha-dich.epub")
        payload = self.index.entry_payload(card["best"])
        self.assertEqual(payload["progress"], {"chapter": 2, "total": 3, "pct": 67})
        self.assertEqual(payload["status"], "partial")

    def test_two_identical_files_are_flagged_as_duplicates(self):
        twin = os.path.join(self.books_dir, "Alpha copy.epub")
        shutil.copyfile(self.source, twin)
        self.index.scan()
        cards = self.index.groups()
        flagged = [card for card in cards if card["duplicate_of"]]
        # Both cards are flagged: the point is that a copy under another name is
        # the same book, not that one of them is "the" original.
        self.assertEqual(len(flagged), 2)
        self.assertEqual(len({card["book_id"] for card in flagged}), 2)
        self.assertEqual(flagged[0]["duplicate_of"], flagged[1]["duplicate_of"])

    # -- query --------------------------------------------------------
    def test_filters_sort_and_paging(self):
        make_epub(os.path.join(self.books_dir, "Beta.epub"), "Beta", chapters=9)
        make_epub(os.path.join(self.books_dir, "Gamma.epub"), "Gamma", chapters=1)
        self.index.scan()

        page = self.index.query(per_page=2)
        self.assertEqual(page["total"], 3)
        self.assertEqual(len(page["items"]), 2)
        self.assertEqual(page["pages"], 2)
        self.assertEqual(page["facets"]["untranslated"], 3)

        by_name = self.index.query(sort="name", per_page=10)
        self.assertEqual([item["title"] for item in by_name["items"]], ["Alpha", "Beta", "Gamma"])

        by_chapters = self.index.query(sort="chapters", per_page=10)
        self.assertEqual(by_chapters["items"][0]["title"], "Beta")

        searched = self.index.query(q="bet", per_page=10)
        self.assertEqual([item["title"] for item in searched["items"]], ["Beta"])
        # Facet counts describe what the current search matched, so the badges
        # next to the filters never promise rows the list will not show.
        self.assertEqual(searched["facets"]["all"], 1)

    def test_query_reports_indexing_instead_of_waiting(self):
        self.assertTrue(self.index.empty())
        self.assertIn("scanning", self.index.query())

    # -- detail and chapters ------------------------------------------
    def test_detail_lists_chapters_and_survives_a_missing_book(self):
        self.index.scan()
        card = self.index.groups()[0]
        self.assertEqual(self.index.detail(card["book_id"])["chapters"], [])
        self.assertEqual(self.index.ensure_chapters(card["book_id"]), 3)
        detail = self.index.detail(card["book_id"])
        self.assertEqual([row["n"] for row in detail["chapters"]], [1, 2, 3])
        self.assertGreater(detail["chapters"][0]["chars"], 0)

        os.remove(self.source)
        self.index.scan()
        self.assertIsNone(self.index.detail(card["book_id"]))

    def test_detail_404_for_unknown_book(self):
        self.index.scan()
        self.assertIsNone(self.index.detail("does-not-exist"))

    # -- continue reading ---------------------------------------------
    def test_continue_reading_uses_the_reader_sidecar(self):
        from webui import reader

        self.index.scan()
        card = self.index.groups()[0]
        reader.save_state(self.source, {"pos": {"ch": 2, "pct": 66}})
        self.index.scan()
        items = self.index.continue_reading()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["book_id"], card["book_id"])
        self.assertEqual(items[0]["read"]["chapter"], 2)
        self.assertGreater(items[0]["read"]["at"], 0)

    def test_reading_position_refreshes_without_a_restart(self):
        from webui import reader

        self.index.scan()
        self.assertIsNone(self.index.groups()[0]["read"])

        reader.save_state(self.source, {"pos": {"ch": 2}})
        # The list must not rescan on every request...
        self.assertFalse(self.index.maybe_refresh(min_interval=600))
        # ...but the position a phone just wrote has to show up on its own.
        self.assertTrue(self.index.maybe_refresh(min_interval=0))
        for _ in range(200):
            if not self.index.status()["scanning"]:
                break
            time.sleep(0.05)
        read = self.index.continue_reading()[0]["read"]
        self.assertEqual(read["chapter"], 2)
        self.assertEqual(read["path"], self.source)
        # A sidecar stores a chapter, not a percentage: derive it from the count.
        self.assertEqual(read["pct"], 50)

    def test_reading_position_is_per_file_not_per_card(self):
        """Each file keeps its own position; the card only knows the newest.

        The card page resumes whichever version its <select> shows, so
        "Đọc tiếp chương N" must come from that file's sidecar. Before this the
        card exposed a single position (the last-read file of the group), and
        picking "bản gốc" opened the translation's chapter — or the reverse.
        """
        from webui import reader

        output = os.path.join(self.books_dir, "Alpha.translated.epub")
        make_epub(output, "Alpha", chapters=3)
        self.index.scan()
        self.assertEqual(len(self.index.groups()), 1)  # one card, two files

        reader.save_state(output, {"pos": {"ch": 3}})
        reader.save_state(self.source, {"pos": {"ch": 2}})
        # Make the source the most recent read of the group (`pos_at` decides).
        state_path = reader.state_path_for(self.source)
        later = time.time() + 60
        os.utime(state_path, (later, later))
        self.index.scan()

        card = self.index.groups()[0]
        self.assertEqual(card["read"]["path"], self.source)  # card summary

        rows = {row["path"]: row for row in card["entries"]}
        self.assertEqual(rows[self.source]["pos_chapter"], 2)
        self.assertEqual(rows[output]["pos_chapter"], 3)

        payload = {item["path"]: item for item in self.index._card_payload(card)["entries"]}
        self.assertEqual(payload[self.source]["read"]["chapter"], 2)
        self.assertEqual(payload[output]["read"]["chapter"], 3)
        self.assertGreaterEqual(payload[output]["read"]["at"], 0)

        # A file that was never opened reports no position at all, so the UI
        # says "Đọc sách" instead of borrowing the other file's chapter.
        never = os.path.join(self.books_dir, "Alpha.epub.bak.epub")
        make_epub(never, "Alpha two", chapters=3)
        self.index.scan()
        other = next(
            item for card in self.index.query(per_page=50)["items"]
            for item in card["entries"] if item["path"] == never
        )
        self.assertIsNone(other["read"])

        # The drawer reads the same per-file positions.
        detail = self.index.detail(card["book_id"])
        detail_rows = {item["path"]: item for item in detail["entries"]}
        self.assertEqual(detail_rows[self.source]["read"]["chapter"], 2)
        self.assertEqual(detail_rows[output]["read"]["chapter"], 3)

    # -- collections ---------------------------------------------------
    def test_collections_membership(self):
        self.index.scan()
        card = self.index.groups()[0]
        created = self.index.create_collection("Đang đọc")
        self.assertEqual(self.index.create_collection("Đang đọc")["id"], created["id"])
        self.index.set_collection_books(created["id"], [card["book_id"]])
        self.assertEqual(self.index.collections()[0]["count"], 1)
        self.assertEqual(self.index.query(collection=created["id"])["total"], 1)
        self.index.set_collection_books(created["id"], [card["book_id"]], add=False)
        self.assertEqual(self.index.query(collection=created["id"])["total"], 0)
        self.index.delete_collection(created["id"])
        self.assertEqual(self.index.collections(), [])

    def test_collection_requires_a_name(self):
        with self.assertRaises(ValueError):
            self.index.create_collection("   ")


if __name__ == "__main__":
    unittest.main(verbosity=2)
