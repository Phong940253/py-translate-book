"""Regressions in the library index: stale rows, lost collections, long locks."""

import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from tests.test_library_index import make_epub
from webui import books as book_store
from webui import library_db, reader


class FixLibraryIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lib-fix-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.books = os.path.join(self.tmp, "books")
        self.jobs = os.path.join(self.tmp, "jobs")
        os.makedirs(self.books)
        os.makedirs(self.jobs)
        patch = mock.patch.object(book_store, "_job_files", side_effect=lambda: [
            os.path.join(self.jobs, name) for name in sorted(os.listdir(self.jobs))])
        patch.start()
        self.addCleanup(patch.stop)
        self.source = self.book("Alpha.epub", "Alpha")
        self.index = self.open_index()

    def open_index(self):
        index = library_db.LibraryIndex(
            os.path.join(self.tmp, "library.sqlite3"), [self.books], tts_db=None)
        self.addCleanup(index.close)
        return index

    def book(self, name, title, chapters=2):
        path = os.path.join(self.books, name)
        make_epub(path, title, chapters=chapters)
        return path

    def translate(self, name, **checkpoint):
        output = self.book(name, "Bản dịch")
        with open(output + ".checkpoint.json", "w", encoding="utf-8") as handle:
            json.dump({"input": self.source, "output": output, **checkpoint}, handle)
        return output

    def search(self, query):
        """What the route does, waiting for the background thread."""
        if self.index.search_needed(query):
            self.index.search_start(query)
        deadline = time.time() + 10
        while time.time() < deadline:
            state = self.index.search_state(query)
            if state["state"] != "running":
                return state
            time.sleep(0.02)
        self.fail("search did not finish")

    def test_one_odd_state_file_does_not_stop_the_scan(self):
        for content in ('{"pos": "x"}', "[1]", '{"pos": {"ch": Infinity, "pct": Infinity}}',
                        '{"pos": {"ch": 1e300}}'):
            with open(reader.state_path_for(self.source), "w", encoding="utf-8") as handle:
                handle.write(content)
            self.assertNotIn("error", self.index.scan(), content)
        self.assertEqual(len(self.index.groups()), 1)

    def test_a_search_is_repeated_when_the_library_changed(self):
        self.index.scan()
        first = self.search("chapter")
        self.assertEqual(first["state"], "done")
        self.assertFalse(self.index.search_needed("chapter"), "polling would never end")
        self.book("Beta.epub", "Beta")
        self.index.scan()
        with mock.patch.object(library_db, "_SEARCH_FRESH_SECS", 0):
            self.assertTrue(self.index.search_needed("chapter"))
            again = self.search("chapter")
        self.assertGreater(again["hits"], first["hits"])

    def test_a_search_cut_off_by_a_restart_starts_again(self):
        self.index.scan()
        self.search("chapter")
        db = self.index._connect()
        db.execute("UPDATE search_job SET state='running'")
        db.commit()
        self.index.close()
        self.index = self.open_index()
        self.assertTrue(self.index.search_needed("chapter"))
        self.assertEqual(self.search("chapter")["state"], "done")

    def test_the_chapter_list_follows_the_file(self):
        self.index.scan()
        book_id = self.index.groups()[0]["book_id"]
        before = self.index.ensure_chapters(book_id)
        self.assertEqual(self.index.ensure_chapters(book_id), before)
        self.book("Alpha.epub", "Alpha", chapters=5)
        self.index.scan()
        self.assertEqual(self.index.ensure_chapters(book_id), before + 3)

    def test_detail_lists_jobs_of_the_configured_folder(self):
        self.index.scan()
        with open(os.path.join(self.jobs, "j1.json"), "w", encoding="utf-8") as handle:
            json.dump({"id": "j1", "status": "done", "created_at": 1,
                       "params": {"input": self.source}}, handle)
        detail = self.index.detail(self.index.groups()[0]["book_id"])
        self.assertEqual([job["id"] for job in detail["jobs"]], ["j1"])

    def test_books_are_parsed_without_holding_the_database(self):
        real = book_store.epub_facts
        held = []

        def facts(path):
            held.append(self.index._lock.locked())
            return real(path)

        with mock.patch.object(book_store, "epub_facts", facts):
            self.index.scan()
        self.assertEqual(held, [False])

    def test_a_linked_translation_keeps_the_card_and_its_collections(self):
        self.index.scan()
        book_id = self.index.groups()[0]["book_id"]
        self.translate("Aardvark.epub", last_completed_chapter=1, to_chapter=3)
        self.index.scan()
        self.assertEqual([card["book_id"] for card in self.index.groups()], [book_id])

    def test_a_renamed_book_stays_in_its_collections(self):
        self.index.scan()
        old_id = self.index.groups()[0]["book_id"]
        db = self.index._connect()
        db.execute("INSERT INTO collection_book(collection_id, book_key, added_at) "
                   "VALUES(1, ?, 5)", (old_id,))
        db.commit()
        os.rename(self.source, os.path.join(self.books, "Zulu.epub"))
        self.index.scan()
        new_id = self.index.groups()[0]["book_id"]
        self.assertNotEqual(new_id, old_id)
        rows = db.execute("SELECT book_key FROM collection_book").fetchall()
        self.assertEqual([row[0] for row in rows], [new_id])

    def test_a_removed_checkpoint_resets_the_status(self):
        output = self.translate("Other.epub", last_completed_chapter=1, to_chapter=3)
        self.index.scan()
        rows = {row["path"]: row for row in self.index._rows()}
        self.assertEqual(rows[output]["status"], "partial")
        os.remove(output + ".checkpoint.json")
        self.index.scan()
        rows = {row["path"]: row for row in self.index._rows()}
        self.assertEqual((rows[output]["kind"], rows[output]["status"]),
                         ("source", "untranslated"))


if __name__ == "__main__":
    unittest.main()
