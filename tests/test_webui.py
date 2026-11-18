"""Offline smoke tests for the Flask web UI.

We stub ``build_engine`` (so no real AI call) and ``DiscordNotifier`` (no
webhook spam), then exercise the full web flow: create a job via the form,
let the background runner finish, and assert the output EPUB is produced.
"""

import os
import atexit
import base64
import hashlib
import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Importing webui.app constructs the default registry, which relabels any
# "running" jobs on disk as interrupted. Keep that away from the real
# webui/jobs/ directory when a user is translating while tests run.
_TEST_JOB_DIR = tempfile.mkdtemp(prefix="pytb-test-jobs-")
atexit.register(shutil.rmtree, _TEST_JOB_DIR, ignore_errors=True)
os.environ["PYTB_JOB_DIR"] = _TEST_JOB_DIR

from ebooklib import epub

from pytb.engines.base import TranslationEngine
from webui import app as webui_app

PROJECT_ROOT = webui_app.PROJECT_ROOT


class StubEngine(TranslationEngine):
    def __init__(self):
        super().__init__(from_lang="EN", to_lang="VI")

    def supports_batch(self):
        return False

    def translate(self, text):
        return text.replace("Hello", "Xin chào").replace("world", "thế giới")


class BadStructureEngine(TranslationEngine):
    """Returns output with every HTML tag stripped -> HTML structure mismatch.

    Strips *all* tags (not just ``<p>``) so the mismatch survives retries: the
    retry prompt itself contains ``<br>``, which would otherwise let a
    ``<p>``-only stripper pass the structural check on attempt 2.
    """

    def __init__(self):
        super().__init__(from_lang="EN", to_lang="VI")

    def supports_batch(self):
        return False

    def translate(self, text):
        return re.sub(r"<[^>]+>", "", text)


class _SubprocSlowEngine(TranslationEngine):
    """Top-level (picklable) slow engine for the subprocess worker test.

    Defined at module level (not nested) so a spawned child can unpickle the
    instance it receives as a ``run_translation`` engine argument.
    """

    def supports_batch(self):
        return False

    def __init__(self):
        super().__init__(from_lang="EN", to_lang="VI")

    def translate(self, text):
        time.sleep(0.6)
        return text.replace("Hello", "Xin chào")


class _FakeBookDoc:
    """Minimal BookDoc stand-in for the TTS cache job tests."""

    def __init__(self, texts):
        # texts = {chapter_number: [paragraph, ...]}
        self._texts = texts
        self.path = "fake-book.epub"
        self.chapters = [
            {"chars": sum(len(t) for t in texts[n])} for n in sorted(texts)
        ]

    def chapter(self, n):
        if n not in self._texts:
            raise ValueError(f"Chapter {n} out of range")
        return {"items": [{"type": "p", "text": t} for t in self._texts[n]]}


def _make_epub(path):
    book = epub.EpubBook()
    book.set_identifier("webui-test")
    book.set_title("WebUI Test")
    book.set_language("en")
    ch = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
    ch.content = b"<html><body><p>Hello world sample text here</p></body></html>"
    book.add_item(ch)
    book.spine = ["nav", "ch1.xhtml"]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(path, book, {})


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M8AAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)


def _make_epub_with_cover(path, with_cover=True):
    book = epub.EpubBook()
    book.set_identifier("webui-cover-test")
    book.set_title("Cover Test")
    book.set_language("en")
    if with_cover:
        img = epub.EpubImage()
        img.id = "cover"
        img.file_name = "cover.png"
        img.media_type = "image/png"
        img.content = _PNG
        book.add_item(img)
    ch = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
    ch.content = b"<html><body><p>Hello</p></body></html>"
    book.add_item(ch)
    book.spine = ["nav", "ch1.xhtml"]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(path, book, {})


class TestWebUI(unittest.TestCase):
    def _post_job(self, values):
        """Create a job through the JSON API and return its id.

        Kept next to the tests because most of them were written against the
        old server-rendered form and only need "a running job"."""
        payload = {"engine": values.get("engine", "openai"), "input": values["input"]}
        for key in ("output", "from_lang", "to_lang", "config_path", "description"):
            if values.get(key):
                payload[key] = values[key]
        for key in ("from_chapter", "to_chapter"):
            if values.get(key) not in (None, ""):
                payload[key] = int(values[key])
        response = self.client.post("/api/jobs", json=payload)
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        return response.get_json()["job"]["id"]

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src = os.path.join(self.tmp, "in.epub")
        self.out = os.path.join(self.tmp, "out.epub")
        _make_epub(self.src)

        import pytb.job as job_mod
        import pytb.discord_notifier as dn_mod

        self._orig_build = job_mod.build_engine
        self._orig_discord = dn_mod.DiscordNotifier.send_translation_completed
        job_mod.build_engine = lambda *a, **k: StubEngine()
        dn_mod.DiscordNotifier.send_translation_completed = staticmethod(lambda **k: None)

        from webui import app as webui_app
        from pytb.registry import JobRegistry

        # Isolate jobs in a temp registry so test jobs don't persist in the real
        # webui/jobs/ directory (the "Jobs gần đây" list). Restored in cleanup.
        self._orig_registry = webui_app.registry
        webui_app.registry = JobRegistry(self.tmp)
        self.addCleanup(setattr, webui_app, "registry", self._orig_registry)

        self.app = webui_app.app
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        self.registry = webui_app.registry

        # Force the in-process thread worker for these tests: the parent patches
        # build_engine (which does not cross into a spawned child), and the
        # thread shares the in-memory Job object the assertions read.
        import pytb.runner as cr_mod

        self._orig_use_process = cr_mod._USE_PROCESS
        cr_mod._USE_PROCESS = False
        self.addCleanup(setattr, cr_mod, "_USE_PROCESS", self._orig_use_process)

    def tearDown(self):
        import pytb.job as job_mod
        import pytb.discord_notifier as dn_mod

        job_mod.build_engine = self._orig_build
        dn_mod.DiscordNotifier.send_translation_completed = self._orig_discord


    def test_html_and_api_pages_are_never_cached(self):
        """F5 (soft reload) must always re-read data from the server, so the
        app shell and every JSON API response carry Cache-Control: no-store."""
        shell = self.client.get("/")
        if shell.status_code == 503:
            self.skipTest("frontend not built (cd frontend && npm run build)")
        self.assertEqual(shell.status_code, 200)
        self.assertIn(shell.headers.get("Cache-Control"), ("no-cache", "no-store"))

        for path in ("/api/jobs", "/api/library", "/health"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertEqual(
                r.headers.get("Cache-Control"),
                "no-store",
                f"{path} must be marked no-store",
            )

    def test_book_cover_route(self):
        # Cover bytes are served for an EPUB under PROJECT_ROOT; a path outside
        # it and an EPUB with no cover both answer the placeholder, so a grid of
        # 60 cards does not spray console errors.
        cover_path = os.path.join(PROJECT_ROOT, "_test_cover.epub")
        nocov_path = os.path.join(PROJECT_ROOT, "_test_nocover.epub")
        _make_epub_with_cover(cover_path, with_cover=True)
        _make_epub_with_cover(nocov_path, with_cover=False)
        self.addCleanup(lambda: os.path.exists(cover_path) and os.remove(cover_path))
        self.addCleanup(lambda: os.path.exists(nocov_path) and os.remove(nocov_path))

        r = self.client.get("/api/books/cover?path=" + cover_path)
        self.assertEqual(r.status_code, 200, "cover should be served")
        self.assertTrue(r.content_type.startswith("image/"))
        self.assertEqual(r.data, _PNG)
        # the lock-screen artwork is refetched on every metadata assignment —
        # cache it client-side instead of hitting the server per paragraph
        self.assertIn("max-age", r.headers.get("Cache-Control", ""))

        bad = self.client.get("/api/books/cover?path=/etc/passwd")
        self.assertEqual(bad.status_code, 200, "path outside PROJECT_ROOT -> placeholder")
        self.assertIn("svg", bad.content_type)

        missing = self.client.get("/api/books/cover?path=" + nocov_path)
        self.assertEqual(missing.status_code, 200, "no cover -> placeholder")
        self.assertIn("svg", missing.content_type)
        self.assertIn("max-age", missing.headers.get("Cache-Control", ""),
                      "negative answers must be cacheable too")


    @staticmethod
    def _fake_library():
        """Two groups — one fully translated, one untranslated."""
        src_path = os.path.join(PROJECT_ROOT, "_test_cover.epub")

        def entry(base, title, kind, status, label, name):
            return {
                "name": name, "path": src_path, "size_mb": 0.0,
                "has_checkpoint": False, "base_name": base, "kind": kind,
                "status": status, "label": label, "progress": None,
                "source_path": src_path, "translations": [], "chapters": 1,
                "meta": {"title": title, "creator": "Jane", "language": "en"},
            }

        src = entry("Done", "Done Book", "source", "untranslated", "Nguồn",
                    "Done.epub")
        tr = entry("Done", "Done Book", "translated", "done", "Đã dịch",
                   "Done-dich.epub")
        src["translations"] = [os.path.normcase(os.path.abspath(src_path))]
        done_group = {"base_name": "Done", "title": "Done Book", "source": src,
                      "entries": [src, tr], "translations": [tr],
                      "rank": "done", "rank_label": "Đã dịch"}
        untr = entry("Todo", "Todo Book", "source", "untranslated", "Nguồn",
                     "Todo.epub")
        todo_group = {"base_name": "Todo", "title": "Todo Book", "source": untr,
                      "entries": [untr], "translations": [],
                      "rank": "untranslated", "rank_label": "Chưa dịch"}
        return {"groups": [todo_group, done_group], "stats": {"total": 2, "files": 3,
                "untranslated": 1, "partial": 0, "assumed": 0, "done": 1}}


    def test_delete_job_drops_record_but_keeps_the_book(self):
        job = self.registry.create(
            {"engine": "openai", "input": "/tmp/in.epub", "output": "/tmp/out.epub"}
        )
        job.status = "done"
        self.registry.save(job)
        book = os.path.join(self.tmp, "out.epub")
        with open(book, "w", encoding="utf-8") as fh:
            fh.write("epub")

        r = self.client.delete(f"/api/jobs/{job.id}")
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(self.registry.get(job.id))
        self.assertTrue(os.path.exists(book), "deleting a job must not delete the book")

        # a second delete answers 404: the record is gone
        r2 = self.client.delete(f"/api/jobs/{job.id}")
        self.assertEqual(r2.status_code, 404)

    def test_delete_job_refuses_while_running(self):
        job = self.registry.create(
            {"engine": "openai", "input": "/tmp/in.epub", "output": "/tmp/out.epub"}
        )
        job.status = "running"
        self.registry.save(job)
        self.assertEqual(self.client.delete(f"/api/jobs/{job.id}").status_code, 409)
        self.assertIsNotNone(self.registry.get(job.id))

    def test_v2_delete_job(self):
        job = self.registry.create(
            {"engine": "openai", "input": "/tmp/in.epub", "output": "/tmp/out.epub"}
        )
        job.status = "error"
        self.registry.save(job)
        r = self.client.delete(f"/api/jobs/{job.id}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["deleted"], job.id)
        self.assertIsNone(self.registry.get(job.id))

    def test_books_and_dashboard_skip_library_build(self):
        # Shell rendering must not trigger the expensive per-request build.
        real = webui_app.build_library

        def fake(*a, **k):
            raise AssertionError("build_library must not run for shell render")

        webui_app.build_library = fake
        self.addCleanup(setattr, webui_app, "build_library", real)
        for path in ("/", "/books"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)

    def _temp_library(self):
        """A two-book index (one finished translation) as the app's LIBRARY."""
        from tests.test_library_index import make_epub
        from webui import library_db

        books = os.path.join(self.tmp, "library")
        os.makedirs(books, exist_ok=True)
        make_epub(os.path.join(books, "Done.epub"), "Done Book", chapters=1)
        make_epub(os.path.join(books, "Todo.epub"), "Todo Book", chapters=1)
        out = os.path.join(books, "Done-dich.epub")
        make_epub(out, "Done Book", chapters=1)
        with open(out + ".checkpoint.json", "w", encoding="utf-8") as fh:
            json.dump({"input": os.path.join(books, "Done.epub"), "output": out,
                       "last_completed_chapter": 1, "to_chapter": 1,
                       "completed": True}, fh)
        index = library_db.LibraryIndex(
            os.path.join(self.tmp, "library.sqlite3"), [books], tts_db=None)
        index.scan()
        real = webui_app.LIBRARY
        webui_app.LIBRARY = index

        def restore():
            webui_app.LIBRARY = real
            index.close()

        self.addCleanup(restore)
        return index

    def test_api_library_json(self):
        self._temp_library()
        r = self.client.get("/api/library")
        self.assertEqual(r.status_code, 200)
        payload = r.get_json()
        self.assertEqual(payload["locale"], "vi")
        self.assertEqual(payload["stats"]["total"], 2)
        self.assertEqual([g["rank"] for g in payload["groups"]],
                         ["untranslated", "done"])
        done = payload["groups"][1]
        self.assertEqual(done["rank_label"], "Đã dịch")
        tr = [e for e in done["entries"] if e["kind"] == "translated"][0]
        self.assertEqual(tr["label"], "Đã dịch")
        self.assertEqual(done["source"]["meta"]["title"], "Done Book")
        # Internal keys must not leak to the client.
        for g in payload["groups"]:
            for e in g["entries"]:
                self.assertNotIn("abs", e)

    def test_api_library_items_filters_and_pages(self):
        self._temp_library()
        payload = self.client.get(
            "/api/library/items?status=done&sort=name&per_page=1").get_json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["items"][0]["rank"], "done")
        self.assertEqual(payload["facets"]["done"], 1)
        self.assertEqual(payload["facets"]["all"], 2)
        self.assertIn("scanning", payload)

        searched = self.client.get("/api/library/items?q=todo").get_json()
        self.assertEqual([item["title"] for item in searched["items"]],
                         ["Todo Book"])

        bad = self.client.get("/api/library/items?collection=abc")
        self.assertEqual(bad.status_code, 400)

    def test_api_library_refresh_starts_a_scan(self):
        self._temp_library()
        r = self.client.post("/api/library/scan")
        self.assertEqual(r.status_code, 200)
        self.assertIn("state", r.get_json())
        # The legacy list still answers while a scan runs.
        self.assertEqual(self.client.get("/api/library?refresh=1").status_code, 200)
        status = self.client.get("/api/library/status").get_json()
        self.assertIn("stats", status)
        self.assertEqual(status["stats"]["total"], 2)

    def test_api_library_json_locale(self):
        self._temp_library()
        payload = self.client.get("/api/library?lang=en").get_json()
        self.assertEqual(payload["locale"], "en")
        done = [g for g in payload["groups"] if g["rank"] == "done"][0]
        self.assertEqual(done["rank_label"], "Done")
    def test_preview_rejects_bad_path_with_json(self):
        r = self.client.get("/api/books/preview?path=/etc/passwd&chapter=1")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.is_json)
        self.assertIn("error", r.get_json())

    def test_preview_rejects_invalid_chapter_with_json(self):
        path = os.path.join(PROJECT_ROOT, "_test_preview_bad.epub")
        _make_epub(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        r = self.client.get("/api/books/preview?path=" + path + "&chapter=abc")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.is_json)
        self.assertIn("error", r.get_json())

    def test_preview_ok(self):
        path = os.path.join(PROJECT_ROOT, "_test_preview_ok.epub")
        _make_epub(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        r = self.client.get("/api/books/preview?path=" + path + "&chapter=1")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.is_json)
        payload = r.get_json()
        self.assertIn("Hello world", payload["text"])
        self.assertGreater(payload["total"], 0)

    def test_preview_windows_path_with_backslashes(self):
        # Regression for the reported bug: the Windows path travelled inside a
        # JS string literal and the backslashes were eaten as escapes. The
        # server must accept the fully-serialized path.
        name = "86—EIGHTY-SIX - LN 10-dich.epub"
        path = os.path.join(PROJECT_ROOT, name)
        _make_epub(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        r = self.client.get("/api/books/preview?path=" + path + "&chapter=1")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Hello world", r.get_json()["text"])

    # ------------------------------------------------------------------ /read
    def _reader_epub(self, name="_test_reader.epub"):
        path = os.path.join(PROJECT_ROOT, name)
        _make_epub(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    def _warm_noop(self):
        """Never let a test boot the real TTS model (downloads + ~15s load)."""
        from webui import reader
        return mock.patch.object(reader.ENGINE, "ensure_warm")

    def _reader_multi_epub(self, name="_test_reader_multi.epub"):
        """3 chapters with known words — exercises cross-chapter search."""
        path = os.path.join(PROJECT_ROOT, name)
        book = epub.EpubBook()
        book.set_identifier("webui-search")
        book.set_title("Search Test")
        book.set_language("en")
        texts = [
            "The apple is red. An apple a day.",
            "banana split and more banana",
            "cherry  pie with APPLE sauce",
        ]
        names = []
        for i, text in enumerate(texts, start=1):
            ch = epub.EpubHtml(title=f"Ch{i}", file_name=f"c{i}.xhtml", lang="en")
            ch.content = f"<html><body><p>{text}</p></body></html>".encode()
            book.add_item(ch)
            names.append(ch.file_name)
        book.spine = ["nav"] + names
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub.write_epub(path, book, {})
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path



    def test_reader_search_scans_all_chapters(self):
        path = self._reader_multi_epub("_test_reader_search.epub")

        r = self.client.get("/api/reader/search?path=" + path + "&q=apple")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(data["total"], 3)  # 2 in ch1 + 1 in ch3 (APPLE)
        self.assertFalse(data["truncated"])
        rows = {row["n"]: row for row in data["chapters"]}
        self.assertEqual(set(rows), {1, 3})
        self.assertEqual(rows[1]["count"], 2)
        self.assertEqual(rows[3]["count"], 1)
        self.assertIn("apple", rows[1]["hits"][0]["snip"])

        # case-insensitive
        r = self.client.get("/api/reader/search?path=" + path + "&q=BANANA")
        self.assertEqual(r.get_json()["chapters"][0]["n"], 2)

        # max cap truncates the scan at the first hits
        r = self.client.get("/api/reader/search?path=" + path + "&q=apple&max=2")
        data = r.get_json()
        self.assertEqual(data["total"], 2)
        self.assertTrue(data["truncated"])
        self.assertEqual([row["n"] for row in data["chapters"]], [1])

        # no hits
        r = self.client.get("/api/reader/search?path=" + path + "&q=zzzz")
        self.assertEqual(r.get_json()["total"], 0)
        self.assertEqual(r.get_json()["chapters"], [])

        # validation: empty/oversized query, bad max, foreign path
        r = self.client.get("/api/reader/search?path=" + path + "&q=")
        self.assertEqual(r.status_code, 400)
        r = self.client.get("/api/reader/search?path=" + path + "&q=" + "x" * 201)
        self.assertEqual(r.status_code, 400)
        r = self.client.get("/api/reader/search?path=" + path + "&q=apple&max=nope")
        self.assertEqual(r.status_code, 400)
        r = self.client.get("/api/reader/search?path=/etc/x.epub&q=apple")
        self.assertEqual(r.status_code, 400)

    def test_reader_annotations_crud(self):
        path = self._reader_epub("_test_reader_ann.epub")
        sidecar = os.path.splitext(path)[0] + ".ann.json"
        self.addCleanup(lambda: os.path.exists(sidecar) and os.remove(sidecar))

        # empty before anything was saved
        r = self.client.get("/api/reader/annotations?path=" + path)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json(), {"anns": []})

        # create
        r = self.client.post(
            "/api/reader/annotations",
            json={
                "path": path,
                "ann": {
                    "ch": 1, "item": 0, "quote": "Hello world",
                    "pre": "", "post": "", "color": "blue", "note": "first",
                },
            },
        )
        self.assertEqual(r.status_code, 201)
        ann = r.get_json()
        self.assertTrue(ann["id"])
        self.assertIn("created", ann)
        self.assertIn("updated", ann)
        self.assertEqual(ann["color"], "blue")
        self.assertTrue(os.path.exists(sidecar))

        # list
        r = self.client.get("/api/reader/annotations?path=" + path)
        self.assertEqual(len(r.get_json()["anns"]), 1)

        # update keeps created
        ann["note"] = "edited"
        ann["color"] = "pink"
        r = self.client.put("/api/reader/annotations", json={"path": path, "ann": ann})
        self.assertEqual(r.status_code, 200)
        upd = r.get_json()
        self.assertEqual(upd["note"], "edited")
        self.assertEqual(upd["color"], "pink")
        self.assertEqual(upd["created"], ann["created"])

        # unknown id on PUT → 404
        r = self.client.put(
            "/api/reader/annotations",
            json={"path": path, "ann": dict(ann, id="nope")},
        )
        self.assertEqual(r.status_code, 404)

        # delete → 200, second delete → 404
        url = "/api/reader/annotations?path=" + path + "&id=" + ann["id"]
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertEqual(self.client.delete(url).status_code, 404)
        r = self.client.get("/api/reader/annotations?path=" + path)
        self.assertEqual(r.get_json()["anns"], [])

        # validation: bad payloads → 400
        for bad in (
            {"ch": 1, "quote": ""},                   # empty quote
            {"ch": 0, "quote": "x"},                  # chapter out of range
            {"ch": 1, "quote": "x", "color": "red"},  # unknown color
            {"ch": 1, "quote": "x" * 501},            # quote too long
            None,                                     # not an object
        ):
            r = self.client.post(
                "/api/reader/annotations", json={"path": path, "ann": bad}
            )
            self.assertEqual(r.status_code, 400, bad)

        # foreign path refused
        r = self.client.post(
            "/api/reader/annotations",
            json={"path": "/etc/x.epub", "ann": {"ch": 1, "quote": "x"}},
        )
        self.assertEqual(r.status_code, 400)

    def test_i18n_locales_have_identical_keys(self):
        from webui import i18n as i18n_mod

        vi = set(i18n_mod.TRANSLATIONS["vi"])
        en = set(i18n_mod.TRANSLATIONS["en"])
        self.assertEqual(vi, en)
        # the keys the reader template/js rely on must exist
        for key in ("read.mode_scroll", "read.mode_page", "read.fullscreen",
                    "read.footnote", "read.page_of", "read.eta",
                    "read.time_hm", "read.landmarks", "read.override_font"):
            self.assertIn(key, vi)


    def test_reader_meta_excludes_nav_document(self):
        # The EPUB nav (table of contents) document is also ITEM_DOCUMENT — it
        # must not show up as a readable chapter.
        path = self._reader_epub("_test_reader_meta.epub")
        r = self.client.get("/api/reader/meta?path=" + path)
        self.assertEqual(r.status_code, 200)
        meta = r.get_json()
        self.assertEqual(meta["total"], 1)
        self.assertEqual(meta["chapters"][0]["n"], 1)
        self.assertEqual(meta["title"], "WebUI Test")

    def test_reader_chapter_payload(self):
        path = self._reader_epub("_test_reader_ch.epub")
        r = self.client.get("/api/reader/chapter?path=" + path + "&n=1")
        self.assertEqual(r.status_code, 200)
        ch = r.get_json()
        self.assertEqual(ch["n"], 1)
        self.assertIsNone(ch["prev"])
        self.assertIsNone(ch["next"])
        self.assertEqual(ch["total"], 1)
        self.assertTrue(ch["items"])
        self.assertEqual(ch["items"][0]["type"], "p")
        self.assertIn("Hello world", ch["items"][0]["text"])

    def test_reader_chapter_errors_are_json(self):
        path = self._reader_epub("_test_reader_bad.epub")
        r = self.client.get("/api/reader/chapter?path=" + path + "&n=42")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.is_json)
        self.assertIn("error", r.get_json())

        r = self.client.get("/api/reader/chapter?path=" + path + "&n=abc")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.is_json)

        r = self.client.get("/api/reader/meta?path=" + os.path.join("C:\\", "nope.epub"))
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.is_json)

    # ------------------------------------------------- reader iframe documents
    def _reader_rich_epub(self, name="_test_reader_rich.epub", lang="vi"):
        """2 chapters + image + internal/external/footnote links + CSS."""
        from ebooklib import epub as _epub

        path = os.path.join(PROJECT_ROOT, name)
        book = _epub.EpubBook()
        book.set_identifier("webui-rich")
        book.set_title("Rich Reader")
        book.set_language(lang)
        book.add_item(_epub.EpubItem(
            uid="css", file_name="Styles/main.css", media_type="text/css",
            content=b'body{color:#222}.x{background:url(../Images/p.png)}'))
        img = _epub.EpubImage()
        img.id, img.file_name, img.media_type, img.content = (
            "p", "Images/p.png", "image/png", _PNG)
        book.add_item(img)

        ch1 = _epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="vi")
        ch1.content = (
            '<html><head><title>Ch1 head</title></head><body>'
            '<h2>Chuong 1</h2>'
            '<p onclick="evil()" style="color:red">Doan '
            '<a href="ch2.xhtml#sec">link noi</a> '
            '<a href="https://vi.wikipedia.org/wiki/Truyen">ngoai</a> '
            '<a href="javascript:evil()">js</a>.</p>'
            '<p><img src="../Images/p.png" alt="anh"/></p>'
            '<p>Foot: <a href="#foot1">chú thich</a>.</p>'
            '<aside epub:type="footnote" id="foot1"><p>Noi dung foot.</p></aside>'
            '<table><tr><td>o1</td></tr></table>'
            '<script>bad()</script><iframe src="http://evil"></iframe>'
            '</body></html>'
        )
        ch2 = _epub.EpubHtml(title="Ch2", file_name="ch2.xhtml", lang="vi")
        ch2.content = ('<html><body><h2>Chuong 2</h2>'
                       '<p id="sec">Muc 2 voi <img src="../Images/p.png"/>.</p>'
                       '</body></html>')
        book.add_item(ch1)
        book.add_item(ch2)
        book.spine = ["nav", ch1, ch2]
        book.toc = [_epub.Link("ch1.xhtml", "Chuong 1", "c1"),
                    _epub.Link("ch2.xhtml", "Chuong 2", "c2")]
        book.add_item(_epub.EpubNcx())
        book.add_item(_epub.EpubNav())
        _epub.write_epub(path, book, {})
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    def test_reader_toc_endpoint_maps_nav_to_chapters(self):
        path = self._reader_rich_epub("_test_reader_toc.epub")
        r = self.client.get("/api/reader/toc?path=" + path)
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertIn("toc", data)
        self.assertIn("landmarks", data)
        self.assertIn("pages", data)
        # nav doc itself is not a chapter; its links map to chapter numbers
        self.assertEqual([t["n"] for t in data["toc"]], [1, 2])
        self.assertEqual(data["toc"][0]["children"], [])

    def test_reader_doc_serves_sanitized_chapter_html(self):
        path = self._reader_rich_epub("_test_reader_doc.epub")
        r = self.client.get("/api/reader/doc?path=" + path + "&n=1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "text/html")
        self.assertIn("default-src 'none'", r.headers.get("Content-Security-Policy", ""))
        body = r.get_data(as_text=True)

        self.assertIn('class="rd-content"', body)          # layout wrapper
        self.assertIn("Content-Security-Policy", body)      # CSP meta too
        self.assertNotIn("<script", body.lower())
        self.assertNotIn("onclick", body.lower())
        self.assertNotIn("<iframe", body.lower())
        self.assertNotIn("javascript:", body.lower())
        # internal link → chapter document URL, external kept, table normalized
        flat = body.replace("&amp;", "&")
        self.assertIn("/api/reader/doc?path=", flat)
        self.assertIn("n=2#sec", flat)
        self.assertIn("https://vi.wikipedia.org/wiki/Truyen", body)
        self.assertIn("<tbody>", body)
        self.assertIn('<aside epub:type="footnote"', body)
        # image + book CSS point at the resource endpoint
        self.assertIn("/api/reader/res?path=", flat)
        self.assertIn("ref=Images/p.png", flat)

        # the chapter's own <head><title> is replaced, never shown as a paragraph
        self.assertNotIn("Ch1 head", body)

        # bad chapter → HTML error page, not JSON (it renders in the iframe)
        bad = self.client.get("/api/reader/doc?path=" + path + "&n=42")
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.mimetype, "text/html")

    def test_reader_doc_declares_the_content_language(self):
        # A translation output keeps dc:language=zh in the OPF, but the page
        # shows the TARGET text: declaring zh on Vietnamese makes the browser
        # apply CJK font fallback per glyph and the diacritics render with
        # gaps after every accented letter (the "nặ m / chiế n" bug). The
        # source book keeps its own language; the OPF metadata stays as-is.
        src = self._reader_rich_epub("_test_reader_src.epub", lang="zh")
        body = self.client.get("/api/reader/doc?path=" + src + "&n=1").get_data(as_text=True)
        self.assertIn('<html lang="zh">', body,
                      "source book keeps its own language on the root")

        out = self._reader_rich_epub("_test_reader_out.translated.epub", lang="zh")
        body = self.client.get("/api/reader/doc?path=" + out + "&n=1").get_data(as_text=True)
        self.assertIn('<html lang="vi">', body,
                      "translated content must be declared as Vietnamese")
        self.assertNotIn('<html lang="zh">', body)
        meta = self.client.get("/api/reader/meta?path=" + out).get_json()
        self.assertEqual(meta["language"], "zh", "OPF metadata must stay untouched")


    def test_reader_res_serves_assets_and_refuses_documents(self):
        path = self._reader_rich_epub("_test_reader_res.epub")

        r = self.client.get("/api/reader/res?path=" + path + "&ref=Images/p.png")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "image/png")

        r = self.client.get("/api/reader/res?path=" + path + "&ref=Styles/main.css")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "text/css")
        css = r.get_data(as_text=True)
        self.assertIn("/api/reader/res?ref=EPUB/Images/p.png", css)  # url() rewritten

        # chapters, traversal and unknown files never come out raw
        for ref in ("ch1.xhtml", "../secrets.png", "nope.png", "ch1.xhtml%00.png"):
            r = self.client.get("/api/reader/res?path=" + path + "&ref=" + ref)
            self.assertEqual(r.status_code, 404, ref)

        r = self.client.get("/api/reader/res?path=/etc/x.epub&ref=Images/p.png")
        self.assertEqual(r.status_code, 400)

    def test_reader_state_roundtrip(self):
        from webui import reader as _reader

        path = self._reader_epub("_test_reader_state.epub")
        side = _reader.state_path_for(path)
        self.addCleanup(lambda: os.path.exists(side) and os.remove(side))

        state = {"pos": {"ch": 1, "path": "/4/1", "ratio": 0.25},
                 "settings": {"size": 21, "mode": "page"}}
        r = self.client.put("/api/reader/state", json={"path": path, "state": state})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])

        r = self.client.get("/api/reader/state?path=" + path)
        self.assertEqual(r.status_code, 200)
        payload = r.get_json()
        rev = payload.pop("rev")
        self.assertEqual(payload, state)
        self.assertGreater(rev, 0, "rev is the sidecar mtime, used to detect the other device")

        # A PUT merges: a device that only knows `pos` cannot wipe `settings`
        # saved by the other one, which is what made two-device reading fight.
        r = self.client.put("/api/reader/state",
                            json={"path": path, "state": {"pos": {"ch": 7}}})
        self.assertEqual(r.status_code, 200)
        self.assertGreater(r.get_json()["rev"], 0)
        merged = self.client.get("/api/reader/state?path=" + path).get_json()
        self.assertEqual(merged["pos"], {"ch": 7})
        self.assertEqual(merged["settings"], state["settings"])

        self.assertEqual(
            self.client.put("/api/reader/state", json={"path": path}).status_code, 400)
        self.assertEqual(
            self.client.put("/api/reader/state",
                            json={"path": "/etc/x.epub", "state": {}}).status_code, 400)
        # broken/absent sidecar reads as empty state with a zero revision
        os.remove(side)
        r = self.client.get("/api/reader/state?path=" + path)
        self.assertEqual(r.get_json(), {"rev": 0})

    def test_reading_stats_sync_merges_devices_and_is_idempotent(self):
        from webui import app as webui_app

        path = os.path.join(self.tmp, "reading_stats.json")
        old_path = webui_app.READING_STATS_PATH
        webui_app.READING_STATS_PATH = path
        self.addCleanup(lambda: setattr(webui_app, "READING_STATS_PATH", old_path))

        body = {"device": "phone", "days": {"2024-05-01": 600, "2024-05-02": 60},
                "books": {"F:/b/x.epub": {"title": "X", "seconds": 660, "chapters": 2, "lastReadAt": 5}}}
        r = self.client.post("/api/reading/sync", json=body)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["days"]["2024-05-01"], 600)

        # Re-posting the same device replaces, never adds: 600 stays 600.
        self.client.post("/api/reading/sync", json=body)
        self.assertEqual(self.client.get("/api/reading/stats").get_json()["days"]["2024-05-01"], 600)

        r = self.client.post("/api/reading/sync", json={
            "device": "desktop", "days": {"2024-05-01": 120}, "books": {"F:/b/y.epub": {"title": "Y", "seconds": 120}}})
        merged = r.get_json()
        self.assertEqual(merged["days"]["2024-05-01"], 720, "two devices add up")
        self.assertEqual(merged["books"]["F:/b/x.epub"]["seconds"], 660)
        self.assertEqual(merged["devices"], 2)
        self.assertEqual(self.client.post("/api/reading/sync", json={"days": {}}).status_code, 400)

    def test_tts_voices_reports_engine_state(self):
        from webui import reader
        fake = {
            "state": "ready", "error": None, "load_seconds": 12.3,
            "voices": [{"id": "v1", "label": "Test voice"}], "default": "v1",
        }
        with mock.patch.object(reader.ENGINE, "ensure_warm"), \
                mock.patch.object(reader.ENGINE, "status", return_value=fake):
            r = self.client.get("/api/tts/voices")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(data["state"], "ready")
        self.assertEqual(data["voices"][0]["label"], "Test voice")

    def test_tts_rejects_bad_payload(self):
        from webui import reader
        with mock.patch.object(reader.ENGINE, "ensure_warm"):
            r = self.client.post("/api/tts", json={"text": ""})
            self.assertEqual(r.status_code, 400)
            self.assertIn("error", r.get_json())

            r = self.client.post("/api/tts", json={"text": "x" * (reader.MAX_TEXT + 1)})
            self.assertEqual(r.status_code, 400)

            r = self.client.post("/api/tts", json={"text": "ok", "voice": 42})
            self.assertEqual(r.status_code, 400)

    def test_tts_returns_wav_when_engine_ready(self):
        from webui import reader
        wav = b"RIFF0000WAVEfake"
        segs = [[0, 9, 0.0], [10, 18, 1.25]]
        with mock.patch.object(reader.ENGINE, "ensure_warm"), \
                mock.patch.object(reader.ENGINE, "synthesize", return_value=(wav, segs)) as syn:
            r = self.client.post("/api/tts", json={"text": "Xin chào", "voice": "v1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "audio/wav")
        self.assertEqual(r.get_data(), wav)
        syn.assert_called_once_with("Xin chào", "v1")
        # sentence timing rides along for the client's sentence highlight
        self.assertEqual(json.loads(r.headers["X-TTS-Segs"]), segs)

    def test_tts_503_when_engine_not_ready(self):
        from webui import reader
        with mock.patch.object(reader.ENGINE, "ensure_warm"), \
                mock.patch.object(reader.ENGINE, "synthesize",
                                  side_effect=RuntimeError("tts not ready (state=idle)")):
            r = self.client.post("/api/tts", json={"text": "Xin chào"})
        self.assertEqual(r.status_code, 503)
        self.assertIn("not ready", r.get_json()["error"])

    def test_tts_stream_frames_and_errors(self):
        import struct
        from webui import reader

        def frames(data):
            """uint32be hdrLen | JSON hdr | uint32be wavLen | wav — per piece."""
            out, off = [], 0
            while off < len(data):
                hl = struct.unpack(">I", data[off:off + 4])[0]
                off += 4
                hdr = json.loads(data[off:off + hl])
                off += hl
                wl = struct.unpack(">I", data[off:off + 4])[0]
                off += 4
                out.append((hdr, data[off:off + wl]))
                off += wl
            return out

        with mock.patch.object(reader.ENGINE, "ensure_warm"):
            # validation mirrors /api/tts — bad payloads never stream
            self.assertEqual(
                self.client.post("/api/tts/stream", json={"text": ""}).status_code, 400)
            self.assertEqual(
                self.client.post("/api/tts/stream",
                                 json={"text": "x" * (reader.MAX_TEXT + 1)}).status_code, 400)
            self.assertEqual(
                self.client.post("/api/tts/stream", json={"text": "ok", "voice": 42}).status_code, 400)

            # engine not ready → 503 with the readable error, before any frame
            with mock.patch.object(reader.ENGINE, "synthesize_stream",
                                   side_effect=RuntimeError("tts not ready (state=idle)")):
                r = self.client.post("/api/tts/stream", json={"text": "Xin chào"})
                self.assertEqual(r.status_code, 503)
                self.assertIn("not ready", r.get_json()["error"])

            # ready → one framed piece after another, `final` on the last one
            def fake_stream(text, voice=None):
                yield {"i": 0, "s": 0, "e": 5, "d": 0.5, "sr": 48000,
                       "final": False}, b"RIFFaaaa"
                yield {"i": 1, "s": 6, "e": 11, "d": 0.4, "sr": 48000,
                       "final": True}, b"RIFFbbbb"

            with mock.patch.object(reader.ENGINE, "synthesize_stream",
                                   side_effect=fake_stream) as syn:
                r = self.client.post("/api/tts/stream",
                                     json={"text": "Xin chào bạn", "voice": "v1"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.mimetype, "application/octet-stream")
            got = frames(r.get_data())
            self.assertEqual([h["i"] for h, _ in got], [0, 1])
            self.assertEqual([w for _, w in got], [b"RIFFaaaa", b"RIFFbbbb"])
            self.assertFalse(got[0][0]["final"])
            self.assertTrue(got[1][0]["final"])
            syn.assert_called_once_with("Xin chào bạn", "v1")

            # a mid-stream crash reaches the client as an error frame,
            # not as a dead connection with half a paragraph
            def boom(text, voice=None):
                yield {"i": 0, "s": 0, "e": 3, "d": 0.2, "sr": 48000,
                       "final": False}, b"RIFFaaaa"
                raise RuntimeError("engine died")

            with mock.patch.object(reader.ENGINE, "synthesize_stream",
                                   side_effect=boom):
                r = self.client.post("/api/tts/stream", json={"text": "Xin chào"})
            self.assertEqual(r.status_code, 200)   # headers already sent
            got = frames(r.get_data())
            self.assertEqual(len(got), 2)
            self.assertIn("engine died", got[1][0]["error"])
            self.assertEqual(got[1][1], b"")

    def test_split_for_tts_respects_the_char_limit(self):
        from webui import reader
        long_text = ("Một câu dài. " * 60).strip()
        parts = reader.split_for_tts(long_text)
        self.assertTrue(parts)
        self.assertTrue(all(len(p) <= reader._CHUNK_CHARS for p in parts))
        self.assertEqual(" ".join(parts).replace(" .", "."), long_text)
        self.assertEqual(reader.split_for_tts("   "), [])

    def test_split_for_tts_cuts_at_sentences_and_clauses(self):
        from webui import reader
        # the pre-c47d63c cut, restored after an A/B of rendered WAVs picked it
        # as the original voice: every clause becomes its own infer() call, so
        # the model resets its intonation the way the listener remembers
        text = "Nghe thấy câu này, Tào Sảng cười, chối phắt: “Làm sao có thể chứ?”"
        self.assertEqual(reader.split_for_tts(text),
                         ["Nghe thấy câu này,", "Tào Sảng cười,",
                          "chối phắt:", "“Làm sao có thể chứ?”"])
        self.assertEqual(reader.split_for_tts("Ừ. Đúng vậy. Không nói gì."),
                         ["Ừ.", "Đúng vậy.", "Không nói gì."])
        # a lone sentence has nothing to cut — it stays as-is
        self.assertEqual(reader.split_for_tts("Ừ."), ["Ừ."])

    def test_split_for_tts_long_clause_runs_cut_at_spaces(self):
        from webui import reader
        clause = "một hai ba bốn năm sáu bảy tám chín mười mười một"
        text = ", ".join([clause] * 5) + "."
        self.assertGreater(len(text), reader._CHUNK_CHARS)
        parts = reader.split_for_tts(text)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= reader._CHUNK_CHARS for p in parts))
        # clause pieces keep their trailing comma, joined they rebuild the text
        self.assertTrue(parts[0].endswith(","))
        self.assertEqual(" ".join(parts), reader._collapse(text))

    def test_split_for_tts_seg_offsets_slice_the_collapsed_text(self):
        from webui import reader
        cases = [
            "Một câu ngắn. Câu thứ hai! Câu thứ ba?",
            ("Một câu dài. " * 60).strip(),
            "  khoảng   trắng   giữa  các   từ  ",
            "x" * (reader._CHUNK_CHARS * 2 + 37),   # forced mid-piece cuts
            "clause one, clause two; clause three.",
        ]
        for text in cases:
            collapsed = reader._collapse(text)
            segs = reader.split_for_tts_seg(text)
            pieces = reader.split_for_tts(text)
            self.assertEqual([p for p, _s, _e in segs], pieces, text[:40])
            last_end = 0
            for piece, s, e in segs:
                self.assertEqual(collapsed[s:e], piece, (text[:40], s, e))
                self.assertGreaterEqual(s, last_end)
                self.assertGreater(e, s)
                last_end = e
        self.assertEqual(reader.split_for_tts_seg("   "), [])

    def test_tts_guard_flags_only_overrun_audio(self):
        from webui import reader

        # the real chap_0323 case: 31-char piece, normal ≈1.7–1.9 s,
        # a free-running third copy lands at ≈2.4–2.7 s
        shout = '"Giáo quan tới! Giáo quan tới!"'
        self.assertEqual(len(shout), 31)
        self.assertTrue(reader._suspects_extra_copy(shout, 2.64))
        self.assertTrue(reader._suspects_extra_copy(shout, 2.40))
        self.assertFalse(reader._suspects_extra_copy(shout, 1.84))
        self.assertFalse(reader._suspects_extra_copy(shout, 2.08))

        # 13-char phrase: normal ≈0.93 s stays quiet, a doubled read trips
        self.assertFalse(reader._suspects_extra_copy("Giáo quan tới!", 0.96))
        self.assertTrue(reader._suspects_extra_copy("Giáo quan tới!", 1.92))

        # long pieces: normal ~0.05 s/char never trips; +1.5 s overrun does
        normal64 = 'Giáo quan nhíu mày: "Cậu xem mấy ký túc xá khác còn trống không?'
        self.assertEqual(len(normal64), 64)
        self.assertFalse(reader._suspects_extra_copy(normal64, 3.36))
        self.assertTrue(reader._suspects_extra_copy(normal64, 5.10))

        # floor protects tiny pieces; a doubled short stub still trips
        self.assertFalse(reader._suspects_extra_copy("Ừ.", 0.6))
        self.assertTrue(reader._suspects_extra_copy("Ừ.", 1.2))
        self.assertFalse(reader._suspects_extra_copy("", 0.0))

    # ---------------------------------------------------------- AI lookup

    def _patch_lookup_urlopen(self, seen, reply="nghĩa là …"):
        """Route webui.lookup's HTTP calls into a fake OpenAI response."""
        from webui import lookup as lk_mod

        def fake(req, timeout=None, *a, **k):
            seen["url"] = req.full_url
            seen["auth"] = req.get_header("Authorization")
            seen["body"] = json.loads(req.data.decode("utf-8"))
            seen["timeout"] = timeout

            class _Resp:
                def read(self_inner):
                    return json.dumps(
                        {"choices": [{"message": {"content": "  " + reply + "  "}}]}
                    ).encode("utf-8")

                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, *exc):
                    return False

            return _Resp()

        orig = lk_mod.urllib.request.urlopen
        lk_mod.urllib.request.urlopen = fake
        self.addCleanup(setattr, lk_mod.urllib.request, "urlopen", orig)
        return lk_mod

    def test_lookup_explain_picks_first_usable_provider(self):
        seen = {}
        lk = self._patch_lookup_urlopen(seen)
        cfg = {
            "openai": {"api_key": ""},                 # builtin without key → skip
            "gemini": {"api_key": "", "model": "g"},   # ditto
            "groq": {
                "type": "openai_compatible",
                "base_url": "https://api.groq.com/openai/v1",
                "api_key": "k1",
                "model": "m1",
            },
        }
        out = lk.explain(cfg, "hạ hạ", "ngữ cảnh")
        self.assertEqual(out["engine"], "groq")
        self.assertEqual(out["result"], "nghĩa là …")   # whitespace stripped
        self.assertTrue(seen["url"].endswith("/chat/completions"))
        self.assertEqual(seen["auth"], "Bearer k1")
        self.assertEqual(seen["body"]["model"], "m1")
        # no length/temperature knobs: several models reject non-defaults
        self.assertNotIn("max_tokens", seen["body"])
        self.assertNotIn("temperature", seen["body"])
        user = seen["body"]["messages"][1]["content"]
        self.assertIn("hạ hạ", user)
        self.assertIn("ngữ cảnh", user)

    def test_lookup_maps_builtin_gemini_to_openai_compat(self):
        seen = {}
        lk = self._patch_lookup_urlopen(seen)
        out = lk.explain(
            {"gemini": {"api_key": "AIza", "model": "flash-lite"}}, "truong"
        )
        self.assertEqual(out["engine"], "gemini")
        self.assertIn(
            "generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            seen["url"],
        )

    def test_lookup_engine_preference_and_keyless_provider(self):
        seen = {}
        lk = self._patch_lookup_urlopen(seen)
        cfg = {
            "lookup": {"engine": "ollama"},
            "gemini": {"api_key": "AIza", "model": "g"},
            "ollama": {
                "type": "openai_compatible",
                "base_url": "http://localhost:11434/v1",
                "model": "qwen3:14b",
            },
        }
        out = lk.explain(cfg, "từ")
        self.assertEqual(out["engine"], "ollama")
        self.assertIn("localhost:11434", seen["url"])
        self.assertIsNone(seen["auth"])                 # local box: no Bearer

    def test_lookup_no_usable_provider_raises(self):
        from webui import lookup as lk_mod

        with self.assertRaises(lk_mod.LookupError):
            lk_mod.explain({"openai": {"api_key": ""}}, "từ")

    def test_lookup_http_error_becomes_lookup_error(self):
        import io
        import urllib.error

        seen = {}
        lk = self._patch_lookup_urlopen(seen)

        def boom(req, timeout=None, *a, **k):
            raise urllib.error.HTTPError(
                req.full_url, 429, "Too Many Requests", {},
                io.BytesIO(b'{"error": {"message": "rate limit"}}'),
            )

        orig = lk.urllib.request.urlopen
        lk.urllib.request.urlopen = boom
        self.addCleanup(setattr, lk.urllib.request, "urlopen", orig)
        with self.assertRaises(lk.LookupError) as ctx:
            lk.explain({"gemini": {"api_key": "AIza", "model": "g"}}, "từ")
        self.assertIn("429", str(ctx.exception))

    def test_lookup_falls_back_to_next_provider_on_error(self):
        import io
        import urllib.error

        seen = {}
        lk = self._patch_lookup_urlopen(seen)
        attempts = []

        def fake(req, timeout=None, *a, **k):
            attempts.append(req.full_url)
            if "generativelanguage" in req.full_url:      # first choice: 503 spike
                raise urllib.error.HTTPError(
                    req.full_url, 503, "UNAVAILABLE", {}, io.BytesIO(b"{}")
                )

            class _Resp:
                def read(self_inner):
                    return json.dumps(
                        {"choices": [{"message": {"content": "chữ"}}]}
                    ).encode("utf-8")

                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, *exc):
                    return False

            return _Resp()

        orig = lk.urllib.request.urlopen
        lk.urllib.request.urlopen = fake
        self.addCleanup(setattr, lk.urllib.request, "urlopen", orig)
        cfg = {
            "gemini": {"api_key": "AIza", "model": "g"},
            "groq": {
                "type": "openai_compatible",
                "base_url": "https://api.groq.com/openai/v1",
                "api_key": "k",
                "model": "m",
            },
        }
        out = lk.explain(cfg, "từ")
        self.assertEqual(out["engine"], "groq")
        self.assertEqual(out["result"], "chữ")
        self.assertEqual(len(attempts), 2)                 # gemini → groq, then stop

    def test_lookup_endpoint_validates_text(self):
        self.assertEqual(
            self.client.post("/api/reader/lookup", json={"text": ""}).status_code, 400
        )
        self.assertEqual(
            self.client.post("/api/reader/lookup", json={}).status_code, 400
        )

    def test_lookup_endpoint_success_truncates_input(self):
        with mock.patch(
            "webui.lookup.explain",
            return_value={"engine": "gemini", "result": "nghĩa"},
        ) as ex:
            r = self.client.post(
                "/api/reader/lookup",
                json={"text": "x" * 500, "ctx": "c" * 900},
            )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["result"], "nghĩa")
        from webui import lookup as lk_mod

        args = ex.call_args[0]
        self.assertEqual(len(args[1]), lk_mod.MAX_TEXT)
        self.assertEqual(len(args[2]), lk_mod.MAX_CTX)

    def test_lookup_endpoint_maps_lookup_error_to_502(self):
        from webui import lookup as lk_mod

        with mock.patch(
            "webui.lookup.explain",
            side_effect=lk_mod.LookupError("no provider"),
        ):
            r = self.client.post("/api/reader/lookup", json={"text": "từ"})
        self.assertEqual(r.status_code, 502)
        self.assertIn("no provider", r.get_json()["error"])

    def test_pwa_manifest_and_service_worker(self):
        """The manifest and the worker are served from the built app."""
        if not os.path.isfile(os.path.join(webui_app.DIST, "index.html")):
            self.skipTest("frontend not built (cd frontend && npm run build)")
        m = self.client.get("/manifest.webmanifest")
        self.assertEqual(m.status_code, 200)
        self.assertIn("manifest+json", m.headers.get("Content-Type", ""))
        data = json.loads(m.data)
        self.assertEqual(data["scope"], "/")
        self.assertTrue(data["icons"])
        for icon in data["icons"]:
            r = self.client.get(icon["src"])
            self.assertEqual(r.status_code, 200, icon["src"])
        sw = self.client.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertIn("self.addEventListener", sw.data.decode("utf-8"))
        # the worker must not be cached for long: a new build has to reach
        # installed clients on the next load
        self.assertIn("no-cache", sw.headers.get("Cache-Control", ""))
        # the old /v2 URLs still resolve, one redirect away
        moved = self.client.get("/v2/library")
        self.assertEqual(moved.status_code, 302)
        self.assertTrue(moved.headers["Location"].endswith("/library"))

    def test_tts_engine_synthesizes_with_a_stub_model(self):
        from webui import reader

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append((text, voice))
                return [0.0] * 480

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, segs = eng.synthesize("Một hai ba.", voice="khong-ton-tai")
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(stub.calls[-1][1], "Hải Đăng")  # unknown voice → default
        # segs: [start, end, t] rows over the collapsed text, time ascending
        self.assertEqual(len(segs), 1)
        s, e, t = segs[0]
        self.assertEqual(("Một hai ba."[s:e]), "Một hai ba.")
        self.assertEqual(t, 0.0)

        wav2, _ = eng.synthesize("Một.", voice="Hải Đăng")
        self.assertEqual(stub.calls[-1][1], "Hải Đăng")

        # synthesis LRU: an identical repeat must not hit the model again
        calls_before = len(stub.calls)
        wav3, segs3 = eng.synthesize("Một hai ba.", voice="khong-ton-tai")
        self.assertEqual(len(stub.calls), calls_before)
        self.assertEqual(wav3, wav)
        self.assertEqual(segs3, segs)

        # Defensive clamp: an over-long request must not reach the model whole.
        eng.synthesize("x" * (reader.MAX_TEXT + 500), voice="Hải Đăng")
        self.assertLessEqual(max(len(t) for t, _ in stub.calls), reader.MAX_TEXT)

        with self.assertRaises(RuntimeError):
            reader.TTSEngine().synthesize("chưa sẵn sàng")

    def test_tts_engine_resynthesizes_a_piece_that_overruns(self):
        from webui import reader

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append((text, max_new_frames))
                # an uncapped short phrase free-runs (≈3 s for 11 chars);
                # the capped retry comes back clean (≈0.4 s). Every other
                # piece is clean on the first render.
                secs = (3.0 if text == "Một hai ba." and max_new_frames is None
                        else 0.4)
                return [0.0] * int(48000 * secs)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize("Một hai ba.", voice="Hải Đăng")
        # suspect overrun → one retry, with the tight short-clause cap
        self.assertEqual(stub.calls, [
            ("Một hai ba.", None),
            ("Một hai ba.", reader._retry_frame_cap("Một hai ba.")),
        ])
        expected = reader._to_wav([[0.0] * int(48000 * 0.4)], 48000)
        self.assertEqual(wav, expected)        # the clean sample wins

        # a clean render is never re-synthesized (2 calls → 3, no 4th)
        eng.synthesize("Một câu khác hẳn.", voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 3)

    def test_tts_short_piece_retry_caps_the_free_running_copy(self):
        """The ch152 bug: "Đi thôi." was rendered twice by the model."""
        from webui import reader

        self.assertEqual(reader._retry_frame_cap("“Đi thôi,"), 10)
        self.assertEqual(reader._retry_frame_cap("đi tắm thôi.”"), 12)
        self.assertIsNone(reader._retry_frame_cap(
            "một hai ba bốn năm sáu bảy"))

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None, max_new_frames=None):
                self.calls.append(max_new_frames)
                # 1.44 s is the real measured duplicate for this phrase;
                # capping at 10 frames gives the single clean copy.
                secs = 1.44 if max_new_frames is None else 0.72
                return [0.0] * int(48000 * secs)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        wav, _segs = eng.synthesize("“Đi thôi,”", voice="Hải Đăng")
        self.assertEqual(stub.calls, [None, 10])
        expected = reader._to_wav([[0.0] * int(48000 * 0.72)], 48000)
        self.assertEqual(wav, expected)

    def test_tts_engine_silences_text_it_cannot_read(self):
        from webui import reader

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                # the phonemizer yields no phonemes for Chinese or for
                # punctuation-only text like a lone "？"
                if (any("㐀" <= c <= "鿿" for c in text)
                        or not any(c.isalpha() for c in text)):
                    return []
                return [0.0] * 4800

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "Hải Đăng"
        eng.voices = [{"id": "Hải Đăng", "label": "Hải Đăng"}]

        import io
        import wave

        def dur(wav_bytes):
            with wave.open(io.BytesIO(wav_bytes)) as wf:
                return wf.getnframes() / wf.getframerate()

        # a lone full-width "？": nothing to pronounce → never reaches the
        # model, goes straight to the silence floor
        wav, segs = eng.synthesize("？", voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 0)
        self.assertGreaterEqual(dur(wav), reader._SILENCE_MIN)
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(len(segs), 1)

        # "……" phonemizes to a lone "." token that the model would turn
        # into junk speech (heard as Chinese-sounding gibberish) → pause
        wav_e, segs_e = eng.synthesize("……", voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 0)
        self.assertGreaterEqual(dur(wav_e), reader._SILENCE_MIN)
        self.assertEqual(len(segs_e), 1)

        # an untranslated paragraph: the model IS asked, comes back empty,
        # and the piece becomes silence at reading pace with segs intact
        text = "全班掌声热烈。"
        wav2, segs2 = eng.synthesize(text, voice="Hải Đăng")
        self.assertEqual(len(stub.calls), 1)
        expected = max(len(text) * reader._SILENCE_SEC_PER_CHAR,
                       reader._SILENCE_MIN)
        self.assertAlmostEqual(dur(wav2), expected, places=3)
        s, e, t = segs2[0]
        self.assertEqual(text[s:e], text)
        self.assertEqual(t, 0.0)

        # the empty-output path must not trigger an extra-copy retry loop
        # (no second infer call for unpronounceable text)
        self.assertEqual(len(stub.calls), 1)

    def test_tts_engine_streams_pieces_as_they_render(self):
        from webui import reader

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                if any("㐀" <= c <= "鿿" for c in text):
                    return []
                return [0.0] * int(48000 * 0.3)

        eng = reader.TTSEngine()
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]

        text = ("Câu đầu tiên đọc đủ rõ ràng để làm một mảnh riêng. "
                "Câu thứ hai cũng dài đủ để đứng riêng một mảnh. Hết.")
        pieces = reader.split_for_tts_seg(text)
        self.assertGreater(len(pieces), 1)   # long sentences stay separate

        import io
        import wave

        def dur(wav_bytes):
            with wave.open(io.BytesIO(wav_bytes)) as wf:
                return wf.getnframes() / wf.getframerate()

        out = list(eng.synthesize_stream(text, voice="v1"))
        self.assertEqual(len(out), len(pieces))
        n = len(pieces)
        for idx, ((part, s, e), (hdr, wav)) in enumerate(zip(pieces, out)):
            self.assertEqual(hdr["i"], idx)
            self.assertEqual((hdr["s"], hdr["e"]), (s, e))
            self.assertEqual(text[s:e], part)
            self.assertEqual(hdr["final"], idx == n - 1)
            self.assertEqual(hdr["sr"], 48000)
            self.assertTrue(wav.startswith(b"RIFF"))
            self.assertAlmostEqual(hdr["d"], 0.3, places=2)
            self.assertAlmostEqual(dur(wav), 0.3, places=2)
        self.assertFalse(out[0][0]["final"])
        self.assertTrue(out[-1][0]["final"])

        # a piece the model cannot read arrives as proportional silence
        # instead of a 0-frame WAV the browser could not decode
        out_q = list(eng.synthesize_stream("？", voice="v1"))
        self.assertEqual(len(out_q), 1)
        self.assertGreaterEqual(dur(out_q[0][1]), reader._SILENCE_MIN)

        # piece cache: the repeat above already covered it — no new renders
        calls_before = len(stub.calls)
        out2 = list(eng.synthesize_stream(text, voice="v1"))
        self.assertEqual(len(out2), n)
        self.assertEqual(len(stub.calls), calls_before)

        # the classic endpoint keeps its (wav, segs) contract
        wav2, segs = eng.synthesize(text, voice="v1")
        self.assertTrue(wav2.startswith(b"RIFF"))
        self.assertEqual(len(segs), n)
        self.assertEqual(len(stub.calls), calls_before)  # pieces shared

    # -------------------------------------------------- TTS disk chapter cache
    def _disk_engine(self, tmp=None, stamp=0.1):
        """TTSEngine over a tmp cache dir + a counting stub model."""
        from webui import reader

        if tmp is None:
            tmp = tempfile.mkdtemp(prefix="tts_chapter_cache_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append((text, voice))
                return [0.05] * int(48000 * stamp)

        eng = reader.TTSEngine(cache_dir=tmp)
        stub = _Stub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        return eng, stub, tmp

    def _wait_job(self, eng, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = eng.cache_status()["job"]
            if st and st["state"] != "running":
                return st
            time.sleep(0.01)
        self.fail("cache job did not finish in time")

    def test_tts_disk_cache_read_through_and_inventory(self):
        from webui import reader

        text = "Xin chào thế giới. Một câu thứ hai ở đây."
        eng, stub, tmp = self._disk_engine()
        eng.note_chapter("book.epub", 1)   # what the reader page tells the engine
        wav1, segs1 = eng.synthesize(text, voice="v1")
        self.assertEqual(len(stub.calls), len(reader.split_for_tts(text)))
        self.assertTrue(wav1.startswith(b"RIFF"))
        self.assertGreater(eng.disk.stats()["bytes"], 0)

        # a fresh engine over the same dir never touches the model
        eng2, stub2, _ = self._disk_engine(tmp=tmp)
        wav2, segs2 = eng2.synthesize(text, voice="v1")
        self.assertEqual(stub2.calls, [])                 # served from disk
        self.assertEqual(len(wav2), len(wav1))
        self.assertEqual(segs2, segs1)

        # streaming playback serves the same bundle without the model
        frames = list(eng2.synthesize_stream(text, voice="v1"))
        pieces = reader.split_for_tts_seg(text)
        self.assertEqual(stub2.calls, [])
        self.assertEqual(len(frames), len(pieces))
        self.assertFalse(frames[-1][0]["final"] is False)
        for idx, (header, payload) in enumerate(frames):
            self.assertEqual(header["i"], idx)
            self.assertEqual((header["s"], header["e"]),
                             (pieces[idx][1], pieces[idx][2]))
            self.assertGreater(header["d"], 0)
            self.assertTrue(payload.startswith(b"RIFF"))

        # inventory: planning matches playback; all pieces counted cached
        doc = _FakeBookDoc({1: [text]})
        inv = eng.inspect_cache(doc, 1, "v1")
        self.assertEqual(inv["pieces"], len(reader.split_for_tts(text)))
        self.assertEqual(inv["cached"], inv["pieces"])
        self.assertEqual(inv["chars"], inv["cached_chars"])
        # unknown voice falls back to the default (same file set)
        inv2 = eng.inspect_cache(doc, 1, "khong-co-giong-nay")
        self.assertEqual(inv2["voice"], "v1")
        self.assertEqual(inv2["cached"], inv2["pieces"])
        # a different voice is a different key space
        eng.voices.append({"id": "v2", "label": "v2"})
        self.assertEqual(eng.inspect_cache(doc, 1, "v2")["cached"], 0)

        # clear wipes the store
        eng.clear_cache()
        disk = eng.disk.stats()
        self.assertEqual((disk["files"], disk["bytes"]), (0, 0))

    def test_tts_disk_cache_rejects_duplicate_audio(self):
        """An older pre-render of ch152 stored both copies; reading it must
        miss, re-render, and replace the hash entry instead of replaying it."""
        import numpy as np

        from webui import reader

        text = "“Đi thôi, đi tắm thôi.”"
        pieces = reader.split_for_tts_seg(text)
        eng, _stub, tmp = self._disk_engine()
        # ch152's measured duplicate: 1.44 s for "Đi thôi," and 1.84 s for
        # "đi tắm thôi.”" — exactly the old free-running two-copy render.
        samples = [
            np.full(int(48000 * 1.44), 0.05, dtype=np.float32),
            np.full(int(48000 * 1.84), 0.05, dtype=np.float32),
        ]
        # A store written before the guard existed: bundle files only, no
        # manifest yet, and an entry with no "ok" marker.
        base = eng.disk._base("v1", "book.epub", 152)
        os.makedirs(os.path.dirname(base), exist_ok=True)
        total = sum(len(x) for x in samples)
        with open(base + ".mp3", "wb") as fh:
            fh.write(bytes(total))
        with open(base + ".json", "w", encoding="utf-8") as fh:
            json.dump({"v": reader._CACHE_VER, "voice": "v1",
                       "book": "book.epub", "ch": 152, "sr": 48000,
                       "items": {hashlib.sha1(text.encode("utf-8")).hexdigest(): {
                           "off": 0, "len": total,
                           "parts": [[p[1], p[2], len(x)]
                                     for p, x in zip(pieces, samples)]}}},
                      fh)

        # The bad entry is found but rejected: has_item/get_item both miss,
        # and the manifest forgets it so put_item can append a fix.
        eng2, stub2, _ = self._disk_engine(tmp=tmp)
        self.assertFalse(eng2.disk.has_item("v1", text, len(pieces)))
        self.assertIsNone(eng2.disk.get_item("v1", text, len(pieces)))

        eng2.note_chapter("book.epub", 152)
        wav, _segs = eng2.synthesize(text, voice="v1")
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(len(stub2.calls), len(pieces))  # re-rendered

        # the fresh entry wins on the next process too
        eng3, stub3, _ = self._disk_engine(tmp=tmp)
        self.assertTrue(eng3.disk.has_item("v1", text, len(pieces)))
        eng3.synthesize(text, voice="v1")
        self.assertEqual(stub3.calls, [])

    def test_tts_disk_cache_off_without_a_dir(self):
        from webui import reader

        eng = reader.TTSEngine()
        self.assertIsNone(eng.disk)

        class _Stub:
            sample_rate = 48000

            def infer(self, text, voice=None):
                return [0.05] * 4800

        eng._tts = _Stub()
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        wav, _ = eng.synthesize("Xin chào.")
        self.assertTrue(wav.startswith(b"RIFF"))

    def test_tts_disk_cache_bundles_one_pair_per_chapter(self):
        """A whole chapter costs ONE audio file + ONE index, appended as
        paragraphs are rendered — not one file per paragraph or piece."""
        from webui import reader

        def listing():
            # the sqlite manifest lives in the same directory; count bundles
            return sorted(os.path.join(d, n)
                          for d, _s, ns in os.walk(tmp) for n in ns
                          if n.endswith((".mp3", ".json")))

        eng, stub, tmp = self._disk_engine()
        eng.note_chapter("book.epub", 1)
        texts = ["Đoạn một đủ dài để tách thành mảnh riêng.",
                 "Đoạn hai cũng thế, dài vừa đủ cho một mảnh."]
        for t in texts:
            eng.synthesize(t, voice="v1")

        files = listing()
        self.assertEqual(len(files), 2)                   # one pair, not four
        mp3 = [f for f in files if f.endswith(".mp3")]
        self.assertEqual(len(mp3), 1)
        self.assertEqual(len([f for f in files if f.endswith(".json")]), 1)
        self.assertGreater(os.path.getsize(mp3[0]), 0)

        # a second chapter gets its own pair
        eng.note_chapter("book.epub", 2)
        eng.synthesize("Chương hai một đoạn ngắn.", voice="v1")
        self.assertEqual(len(listing()), 4)

        # both paragraphs stream back from disk on a fresh engine
        eng2, stub2, _ = self._disk_engine(tmp=tmp)
        for t in texts:
            frames = list(eng2.synthesize_stream(t, voice="v1"))
            self.assertEqual(len(frames), len(reader.split_for_tts(t)))
        self.assertEqual(stub2.calls, [])

        # a new paragraph for the same chapter is appended to the existing
        # pair (still four files) and served on the next read
        eng2.note_chapter("book.epub", 1)
        extra = "Đoạn mới thêm vào chương một."
        eng2.synthesize(extra, voice="v1")
        self.assertTrue(stub2.calls)                      # rendered once, live
        self.assertEqual(len(listing()), 4)
        eng3, stub3, _ = self._disk_engine(tmp=tmp)
        eng3.synthesize(extra, voice="v1")
        self.assertEqual(stub3.calls, [])

    def test_tts_disk_cache_skips_silence_and_heals_corruption(self):
        from webui import reader

        eng, stub, tmp = self._disk_engine()
        eng.note_chapter("book.epub", 1)

        # a lone "？" never reaches the model → silence, nothing on disk
        wav, _ = eng.synthesize("？", voice="v1")
        self.assertEqual(stub.calls, [])
        self.assertEqual(eng.disk.stats()["files"], 0)

        # model comes back empty (unreadable paragraph) → silence too
        class _EmptyStub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                return []

        eng._tts = _EmptyStub()
        wav2, _ = eng.synthesize("全班掌声热烈。", voice="v1")
        self.assertTrue(wav2.startswith(b"RIFF"))
        self.assertEqual(eng.disk.stats()["files"], 0)

        # a torn audio file reads as a miss and is replaced by the fresh render
        text = "Chỉ một câu ngắn."
        eng3, stub3, _ = self._disk_engine(tmp=tmp)
        eng3.note_chapter("book.epub", 1)
        eng3.synthesize(text, voice="v1")
        path = eng3.disk._base("v1", "book.epub", 1) + ".mp3"
        with open(path, "wb") as f:
            f.write(b"RIFFgarbage")
        eng4, stub4, _ = self._disk_engine(tmp=tmp)
        eng4.note_chapter("book.epub", 1)
        wav4, _ = eng4.synthesize(text, voice="v1")
        self.assertEqual(len(stub4.calls), 1)             # corrupt → re-rendered
        self.assertTrue(wav4.startswith(b"RIFF"))
        self.assertIsNotNone(eng4.disk.get_item(
            "v1", reader._collapse(text), len(reader.split_for_tts(text))))

    def test_tts_disk_cache_stores_compressed_audio(self):
        import soundfile as sf

        from webui import reader

        eng, _stub, _tmp = self._disk_engine(stamp=0.5)
        eng.note_chapter("book.epub", 1)
        text = "Một câu đủ dài để kiểm tra nén."
        eng.synthesize(text, voice="v1")
        path = eng.disk._base("v1", "book.epub", 1) + ".mp3"
        self.assertTrue(os.path.isfile(path))
        # 0.5 s of float32 samples is ~96 KB in RAM; the on-disk copy is a
        # small fraction of that (MP3, not PCM/WAV).
        raw = 48000 * 0.5 * 4 * len(reader.split_for_tts(text))
        self.assertLess(os.path.getsize(path), raw * 0.5)
        samples, sr = sf.read(path, dtype="float32")
        self.assertEqual(sr, 48000)
        self.assertAlmostEqual(len(samples) / 48000, 0.5, delta=0.1)
        got = eng.disk.get_item("v1", reader._collapse(text),
                                len(reader.split_for_tts(text)))
        self.assertIsNotNone(got)                          # decodes for playback
        self.assertTrue(all(len(chunk) > 0 for chunk in got))

    def test_tts_disk_cache_mp3_quality_keeps_sibilants_clean(self):
        """Regression for the ~58 kbps cache that sounded gritty ("rè").

        The old 0.5 encoder setting lost high-frequency detail on speech.
        A speech-like signal must survive the disk round-trip with both a
        sane bitrate and enough waveform fidelity; otherwise the cache is
        audibly worse than the same render played live.
        """
        import numpy as np

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_cache_quality_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cache = reader.TTSChapterCache(tmp)

        sr = 48000
        t = np.arange(sr, dtype=np.float32) / sr
        rng = np.random.default_rng(1234)
        voiced = (0.30 * np.sin(2 * np.pi * 180 * t)
                  + 0.20 * np.sin(2 * np.pi * 700 * t)
                  + 0.10 * np.sin(2 * np.pi * 3200 * t))
        # A little broadband noise stands in for fricatives/sibilants, the
        # part of speech MP3 at 58 kbps smeared into a gritty edge.
        noise = rng.standard_normal(sr).astype(np.float32) * 0.03
        envelope = 0.55 + 0.45 * np.sin(2 * np.pi * 2.5 * t)
        samples = ((voiced + noise) * envelope * 0.6).astype(np.float32)

        text = "Kiểm tra chất lượng âm thanh."
        pieces = [(text, 0, len(text))]
        self.assertTrue(cache.put_item(
            "v1", "book.epub", 1, text, pieces, [samples], sr))

        path = cache._base("v1", "book.epub", 1) + ".mp3"
        bitrate = os.path.getsize(path) * 8 / (len(samples) / sr)
        self.assertGreaterEqual(
            bitrate, 100_000,
            f"TTS cache bitrate {bitrate / 1000:.1f} kbps is too low; "
            "the old 58 kbps setting was audible as rè")

        got = cache.get_item("v1", reader._collapse(text), len(pieces))
        self.assertIsNotNone(got)
        decoded = np.concatenate(got)
        n = min(len(samples), len(decoded))
        err = samples[:n] - decoded[:n]
        snr = 10 * np.log10(
            float(np.sum(samples[:n] ** 2))
            / max(float(np.sum(err ** 2)), 1e-12))
        self.assertGreater(
            snr, 23.0,
            f"TTS cache SNR {snr:.1f} dB is too low; compression is audible")

    def test_tts_disk_cache_prunes_legacy_wav_pieces(self):
        eng, _stub, tmp = self._disk_engine()
        legacy = os.path.join(tmp, "ab", "deadbeef.wav")
        os.makedirs(os.path.dirname(legacy), exist_ok=True)
        with open(legacy, "wb") as f:
            f.write(b"RIFF-old-format")
        st = eng.disk.stats()
        self.assertEqual((st["files"], st["bytes"]), (0, 0))
        self.assertFalse(os.path.exists(legacy))

    def test_tts_cache_job_renders_chapters_and_skips_cached(self):
        from webui import reader

        eng, stub, _tmp = self._disk_engine()
        doc = _FakeBookDoc({
            1: ["Câu đầu tiên đủ dài để tách thành mảnh. Câu hai cũng đủ dài vậy."],
            2: ["Chương hai chỉ có một đoạn ngắn."],
        })
        eng.start_cache(doc, "v1", 1, 2, book="book.epub")
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["book"], "book.epub")
        self.assertEqual(st["ch_done"], 2)
        self.assertEqual(st["chars_done"], st["chars_total"])
        plan_len = sum(len(reader.TTSEngine.piece_plan(it["text"]))
                       for n in (1, 2) for it in doc.chapter(n)["items"])
        self.assertEqual(len(stub.calls), plan_len)
        for n in (1, 2):
            inv = eng.inspect_cache(doc, n, "v1")
            self.assertGreater(inv["pieces"], 0)
            self.assertEqual(inv["cached"], inv["pieces"])
        self.assertGreater(eng.disk.stats()["bytes"], 0)

        # re-run: everything comes off disk, the model is not called again
        calls = len(stub.calls)
        eng.start_cache(doc, "v1", 1, 2)
        st2 = self._wait_job(eng)
        self.assertEqual(st2["state"], "done", st2)
        self.assertEqual(len(stub.calls), calls)

    def test_pre_render_waits_for_translation_instead_of_validating_first(self):
        """Nothing is checked when the button is pressed: a chapter that is
        still untranslated is waited for, and only skipped when it cannot
        arrive (the finished translation job never covered it)."""
        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_wait_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "book.epub")

        class _Doc(_FakeBookDoc):
            """translated: chapters already done; the checkpoint is the job."""

            def __init__(self, texts, done):
                super().__init__(texts)
                self.path = path
                self.done = done

            def chapter_ready(self, n):
                return n in self.done

        texts = {n: [f"Đoạn văn của chương {n}, đủ dài để thành một mảnh."]
                 for n in range(1, 6)}

        eng, stub, _tmp = self._disk_engine()
        eng_job = None

        def start(doc):
            nonlocal eng_job
            eng_job = eng.start_cache(doc, "v1", 1, 5)
            eng_job = {"job": eng_job}
            eng.cache_status  # noqa: B018
            job = eng._job
            job.poll_interval = 0.02
            job.wait_timeout = 0.3
            return job

        # The translation job never covered chapters 4-5 and has finished:
        # those are skipped, 1-3 render, and pressing the button was accepted
        # even though nothing was translated at that moment.
        # A real pre-render starts while the translation is still running, so
        # the checkpoint exists but the chapters are not written yet. Writing
        # it before the job starts keeps this test off the thread's first poll.
        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            f.write('{"last_completed_chapter": 3, "to_chapter": 5, '
                    '"completed": false}')
        doc = _Doc(texts, set())
        job = start(doc)
        self.assertEqual(job.chapters, 5)             # full range accepted
        job.doc.done = {1, 2, 3}                      # appears while waiting
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["skipped_chapters"], [4, 5])
        self.assertEqual(st["ch_done"], 5)
        self.assertTrue(stub.calls, "nothing was rendered")
        self.assertGreater(eng.inspect_cache(doc, 1, "v1")["cached"], 0)
        self.assertEqual(eng.inspect_cache(doc, 4, "v1")["cached"], 0)

    def test_pre_render_picks_up_chapters_translated_while_it_runs(self):
        """A chapter still untranslated when the job starts is rendered once
        the translation job reaches it — the range is never clamped up front."""
        import threading

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_catchup_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "book.epub")
        converted = threading.Event()

        class _Doc(_FakeBookDoc):
            def __init__(self, texts):
                super().__init__(texts)
                self.path = path

            def chapter_ready(self, n):
                return converted.is_set() or n == 1

        eng, stub, _tmp = self._disk_engine()
        doc = _Doc({1: ["Chương một đã dịch, đủ dài để thành một mảnh."],
                    2: ["Chapter two is still source text."]})
        eng.start_cache(doc, "v1", 1, 2)
        job = eng._job
        job.poll_interval = 0.02
        job.wait_timeout = 5
        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            f.write('{"last_completed_chapter": 1, "to_chapter": 2}')
        deadline = time.time() + 3
        while job.waiting_chapter != 2 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(job.waiting_chapter, 2, "job did not wait for ch2")
        converted.set()                      # the translator finished ch2
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["skipped_chapters"], [])
        self.assertEqual(eng.inspect_cache(doc, 2, "v1")["cached"], 1)

    def test_pre_render_gives_up_when_no_translation_job_exists(self):
        """A source-language book (no checkpoint at all) is skipped, not
        waited on forever."""
        from webui import reader

        class _Doc(_FakeBookDoc):
            def __init__(self, texts):
                super().__init__(texts)
                self.path = os.path.join(tempfile.gettempdir(), "nope.epub")

            def chapter_ready(self, n):
                return False

        eng, _stub, _tmp = self._disk_engine()
        eng.start_cache(_Doc({1: ["下车前调戏了一下黄柏涵。"]}), "v1", 1, 1)
        job = eng._job
        job.poll_interval = 0.02
        job.wait_timeout = 5
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["skipped_chapters"], [1])

    def test_chapter_translation_detection(self):
        from webui import reader

        self.assertTrue(reader.looks_untranslated("下车前调戏了一下黄柏涵。"))
        self.assertFalse(reader.looks_untranslated(
            "Trước khi xuống xe đùa giỡn Huỳnh Bách Hàm."))
        self.assertFalse(reader.looks_untranslated(""))
        self.assertFalse(reader.looks_untranslated(None))
        # a Vietnamese page keeps a few CJK characters — still translated
        self.assertFalse(reader.looks_untranslated(
            "Anh ấy viết chữ 你好 lên bảng rồi cười."))

    def test_chapter_ready_uses_checkpoint_and_text(self):
        """A finished chapter counts as ready even when its text still trips
        the CJK heuristic, and a late chapter is judged on its own (no
        contiguity: chapter 4 is ready while 2-3 are not)."""
        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_ready_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, "book.epub")

        class _Doc(reader.BookDoc):
            def __init__(self):
                self.path = path
                self.chapters = [{"n": i + 1} for i in range(5)]

            def chapter_is_translated(self, n):
                return n == 4          # only a later chapter has a translation

        doc = _Doc()
        self.assertIsNone(reader.checkpoint_info(path))
        self.assertEqual([doc.chapter_ready(n) for n in range(1, 6)],
                         [False, False, False, True, False])

        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            f.write('{"last_completed_chapter": 3, "to_chapter": 3}')
        self.assertEqual(reader.checkpoint_info(path)["last_completed"], 3)
        self.assertEqual([doc.chapter_ready(n) for n in range(1, 6)],
                         [True, True, True, True, False])

        with open(f"{path}.checkpoint.json", "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertIsNone(reader.checkpoint_info(path))
        self.assertEqual(doc.chapter_ready(1), False)

    def test_pre_render_uses_parallel_engine_instances(self):
        """A long chapter is rendered by several engine instances at once: one
        ONNX session never uses more than ~40% of this CPU."""
        import threading

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_parallel_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        state = {"now": 0, "max": 0, "extra": 0}
        gate = threading.Lock()

        class _Stub:
            sample_rate = 48000

            def infer(self, text, voice=None):
                with gate:
                    state["now"] += 1
                    state["max"] = max(state["max"], state["now"])
                time.sleep(0.02)
                with gate:
                    state["now"] -= 1
                return [0.05] * 4800

        def factory():
            state["extra"] += 1
            return _Stub()

        eng = reader.TTSEngine(cache_dir=tmp)
        eng._tts = _Stub()
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        eng.prefetch_workers = 2
        eng._synth_factory = factory      # only extra instances come from here

        texts = [f"Đoạn văn số {i} của chương này, viết đủ dài để thành một mảnh riêng."
                 for i in range(40)]
        doc = _FakeBookDoc({1: texts})
        job = eng.start_cache(doc, "v1", 1, 1)
        self.assertEqual(job["workers"], 2)
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(state["extra"], 1)          # one extra engine built
        self.assertGreaterEqual(state["max"], 2)     # renders really overlapped
        inv = eng.inspect_cache(doc, 1, "v1")
        self.assertEqual(inv["cached"], inv["pieces"])
        self.assertTrue(inv["pieces"] >= len(texts))

        # playback keeps using the warm instance only
        slot = eng.synth_slots(1, "v1")[0]
        self.assertIs(slot.tts, eng._tts)

    def test_status_names_the_chapter_and_piece_each_engine_renders(self):
        """The panel must show both engines: chapter *and* paragraph."""
        import threading

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_active_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        seen = []

        class _Stub:
            sample_rate = 48000

            def __init__(self, name):
                self.name = name

            def infer(self, text, voice=None):
                job = eng._job
                if job is not None:
                    with job._plock:
                        seen.append([dict(item) for item in job._active.values()])
                time.sleep(0.02)
                return [0.05] * 4800

        build = {"n": 0}

        def factory():
            build["n"] += 1
            return _Stub(f"extra{build['n']}")

        eng = reader.TTSEngine(cache_dir=tmp)
        eng._tts = _Stub("warm")
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]
        eng.prefetch_workers = 2
        eng._synth_factory = factory

        texts = [f"Đoạn số {i} của chương, đủ dài để thành một mảnh riêng biệt."
                 for i in range(40)]
        doc = _FakeBookDoc({1: texts})
        eng.start_cache(doc, "v1", 1, 1)
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)

        # The two engines were visible at the same moment, on the same chapter,
        # on different paragraphs.
        overlapping = [row for row in seen if len(row) >= 2]
        self.assertTrue(overlapping, "both engines never reported at once")
        row = overlapping[0]
        self.assertEqual(sorted(item["slot"] for item in row), [1, 2])
        for item in row:
            self.assertEqual(item["ch"], 1)
            self.assertGreaterEqual(item["piece"], 1)
            self.assertGreaterEqual(item["pieces"], item["piece"])
        self.assertNotEqual(row[0]["piece"], row[1]["piece"])
        self.assertEqual(st["active"], [])         # cleared when the job ends

    def test_auto_workers_scale_with_the_chapter_size(self):
        """0 = auto: a short chapter stays on one engine (no ~9 s load), a
        medium one gets two, a long one three, never more than the machine or
        the caller allows."""
        from webui import reader

        eng, _stub, _tmp = self._disk_engine()
        eng.prefetch_workers = 4                    # caller's upper bound
        doc = _FakeBookDoc({1: ["Một đoạn."]})
        job = None
        eng.start_cache(doc, "v1", 1, 1, workers=0)
        job = eng._job
        self.assertTrue(job.auto)
        self.assertEqual(job.max_workers, 4)
        pick = job._target_workers
        self.assertEqual(pick(reader._PARALLEL_MIN_CHARS - 1), 1)   # short
        self.assertEqual(pick(reader._PARALLEL_MIN_CHARS), 2)       # medium
        self.assertEqual(pick(reader._AUTO_CHARS_FOR_THREE - 1), 2)
        self.assertLessEqual(pick(reader._AUTO_CHARS_FOR_THREE), 3)  # long
        self.assertLessEqual(pick(10 ** 6), reader._AUTO_WORKERS_CAP)
        eng.stop_cache()
        self._wait_job(eng)

        # A fixed number is honoured as asked, however small the chapter.
        eng2, _stub2, _tmp2 = self._disk_engine()
        eng2.start_cache(_FakeBookDoc({1: ["Một đoạn."]}), "v1", 1, 1, workers=2)
        job2 = eng2._job
        self.assertFalse(job2.auto)
        self.assertEqual(job2.max_workers, 2)
        self.assertEqual(job2._target_workers(10), 2)
        eng2.stop_cache()
        self._wait_job(eng2)

    def test_auto_never_exceeds_one_engine_on_a_small_machine(self):
        from webui import reader

        eng, _stub, _tmp = self._disk_engine()
        eng.prefetch_workers = 2
        eng.start_cache(_FakeBookDoc({1: ["Một đoạn."]}), "v1", 1, 1, workers=0)
        job = eng._job
        with mock.patch.object(reader.os, "cpu_count", lambda: 2):
            self.assertEqual(job._target_workers(9999), 1)
        eng.stop_cache()
        self._wait_job(eng)

    def test_a_cache_miss_never_walks_the_store(self):
        """A pre-render misses on every new paragraph. Scanning 4600 files per
        miss (~3 s, under the lock the panel needs) is what made chapter 232
        look stuck; the sqlite manifest answers a miss with one index seek."""
        eng, _stub, _tmp = self._disk_engine()
        disk = eng.disk
        walks = {"n": 0}
        real = os.walk

        def counting(*args, **kwargs):
            walks["n"] += 1
            return real(*args, **kwargs)

        disk.warm_index()                # once, ever (migration is a no-op now)
        before = walks["n"]
        with mock.patch("webui.reader.os.walk", counting):
            for index in range(50):
                self.assertFalse(
                    disk.has_item("v1", f"đoạn {index}", 1, refresh=False))
                self.assertFalse(disk.has_item("v1", f"đoạn lạ {index}", 1))
        self.assertEqual(walks["n"], before)   # no scan on the read path

    def test_the_chapter_listing_is_an_index_query(self):
        """The panel polls this every second; it must not walk the store."""
        eng, _stub, _tmp = self._disk_engine()
        doc = _FakeBookDoc({1: ["Một đoạn."]})
        eng.start_cache(doc, "v1", 1, 1, book="b.epub")
        self.assertEqual(self._wait_job(eng)["state"], "done")

        walks = {"n": 0}
        real = os.walk

        def counting(*args, **kwargs):
            walks["n"] += 1
            return real(*args, **kwargs)

        with mock.patch("webui.reader.os.walk", counting):
            first = eng.disk.cached_chapters("b.epub", "v1")
            second = eng.disk.cached_chapters("b.epub", "v1")
            stats = eng.disk.stats()
        self.assertEqual(walks["n"], 0)      # no walk at all
        self.assertEqual(first, second)
        self.assertTrue(first)
        self.assertEqual(stats["files"], 2)

    def test_short_chapter_stays_on_one_engine(self):
        """A short pre-render never pays the ~9 s extra-engine load."""
        from webui import reader

        eng, stub, _tmp = self._disk_engine()

        def factory():
            raise AssertionError("a second engine must not be built")

        eng._synth_factory = factory
        eng.prefetch_workers = 2
        doc = _FakeBookDoc({1: ["Chương ngắn chỉ có một đoạn."]})
        eng.start_cache(doc, "v1", 1, 1)
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(eng.inspect_cache(doc, 1, "v1")["cached"], 1)

    def test_tts_cache_job_stop_halts_between_pieces(self):
        import threading

        from webui import reader

        gate = threading.Event()
        tmp = tempfile.mkdtemp(prefix="tts_cache_stop_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        class _GatedStub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                gate.wait(5)          # hold the first piece
                return [0.05] * 4800

        eng = reader.TTSEngine(cache_dir=tmp)
        stub = _GatedStub()
        eng._tts = stub
        eng.state = "ready"
        eng.default_voice = "v1"
        eng.voices = [{"id": "v1", "label": "v1"}]

        doc = _FakeBookDoc({1: ["Đoạn một đủ dài để thành một mảnh riêng.",
                                "Đoạn hai cũng thế, dài vừa đủ cho một mảnh."]})
        eng.start_cache(doc, "v1", 1, 1)
        deadline = time.time() + 5
        while not stub.calls and time.time() < deadline:
            time.sleep(0.01)
        self.assertTrue(stub.calls, "job never reached the model")
        eng.stop_cache()
        gate.set()
        st = self._wait_job(eng)
        self.assertEqual(st["state"], "stopped")
        self.assertEqual(len(stub.calls), 1)   # held piece done, then stopped

    def _run_with_prerender(self, fake_prerender, fake_translation, **params):
        """Run one translation job with a recording pre-render stand-in."""
        import threading

        from webui import core_runner

        job_params = {
            "engine": "openai",
            "input": self.src,
            "output": self.out,
            "tts_disk_cache": True,
        }
        job_params.update(params)
        job = self.registry.create(job_params)
        worker = threading.Thread(
            target=core_runner._run,
            args=(self.registry, job, dict(job.params)),
            daemon=True,
        )
        with mock.patch.object(core_runner, "run_translation", fake_translation), \
                mock.patch.object(core_runner, "TtsPreRender", fake_prerender):
            worker.start()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        return job

    def test_the_tts_prerender_starts_before_the_first_chapter_is_translated(self):
        """Pre-rendering follows the translation: it is running while chapters
        are still being produced, not started after the last one."""
        import threading

        order = []
        started = threading.Event()

        class _PreRender:
            def __init__(self, output_path, should_stop, log, voice=None, **_kw):
                order.append(("created", output_path))

            def start(self):
                order.append("start")
                started.set()

            def signal_finished(self):
                order.append("finished")

            def stop(self):
                order.append("stop")

        def fake_translation(_config, progress_cb, **_kwargs):
            self.assertTrue(started.is_set(),
                            "the pre-render must already be running")
            progress_cb("chapter_done", {"chapter_number": 1})
            order.append("chapter1")
            progress_cb("chapter_done", {"chapter_number": 2})
            return {"chapters": 2}

        job = self._run_with_prerender(_PreRender, fake_translation)
        self.assertEqual(job.status, "done")
        self.assertEqual(order[0][0], "created")
        self.assertEqual(order[1], "start")
        self.assertLess(order.index("start"), order.index("chapter1"))
        self.assertIn("finished", order)
        self.assertEqual(order[-1], "stop")

    def test_the_prerender_is_told_when_the_translation_is_over(self):
        """The pool polls a "finished" flag: without it, it would wait forever
        for chapters that will never be written."""
        seen = {}

        class _PreRender:
            def __init__(self, output_path, should_stop, log, voice=None, **_kw):
                seen["finished"] = threading.Event()

            def start(self):
                pass

            def signal_finished(self):
                seen["finished"].set()

            def stop(self):
                seen["stopped"] = True

        import threading

        def fake_translation(_config, progress_cb, **_kwargs):
            self.assertFalse(seen["finished"].is_set())
            progress_cb("chapter_done", {"chapter_number": 1})
            return {"chapters": 1}

        job = self._run_with_prerender(_PreRender, fake_translation)
        self.assertEqual(job.status, "done")
        self.assertTrue(seen["finished"].is_set())
        self.assertTrue(seen["stopped"])

    def test_a_stopped_translation_stops_the_prerender(self):
        from pytb.translator import _TranslationStopped as TranslationStopped

        class _PreRender:
            def __init__(self, *args, **_kw):
                pass

            def start(self):
                pass

            def signal_finished(self):
                pass

            def stop(self):
                pass

        def fake_translation(_config, progress_cb, **_kwargs):
            raise TranslationStopped("stop requested")

        job = self._run_with_prerender(_PreRender, fake_translation)
        self.assertEqual(job.status, "stopped")

    def test_a_failing_prerender_never_fails_the_translation(self):
        class _PreRender:
            def __init__(self, *args, **_kwargs):
                raise RuntimeError("no TTS model here")

        def fake_translation(_config, progress_cb, **_kwargs):
            progress_cb("chapter_done", {"chapter_number": 1})
            return {"chapters": 1}

        job = self._run_with_prerender(_PreRender, fake_translation)
        self.assertEqual(job.status, "done")
        self.assertEqual(job.result, {"chapters": 1})


    def test_a_forward_slash_path_is_accepted(self):
        """Browsers rewrite "\\" in a URL to "/", so the reader APIs must take
        either separator — otherwise the v2 reader 400s on its own book."""
        path = self._reader_epub()
        slashed = path.replace(os.sep, "/")
        self.assertNotEqual(slashed, path)
        r = self.client.get("/api/reader/meta?path=%s" % slashed)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        r = self.client.get("/api/reader/state?path=%s" % slashed)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))

    def test_tts_cache_endpoints(self):
        from webui import reader

        path = self._reader_epub()
        with self._warm_noop():
            r = self.client.get("/api/tts/cache/inspect?path=%s&ch=1&voice=v1" % path)
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(data["ch"], 1)
        self.assertEqual(data["voice"], "v1")   # engine not loaded → kept as-is
        self.assertGreaterEqual(data["pieces"], 1)
        self.assertEqual(data["cached"], 0)
        self.assertIn("disk", data)
        self.assertIn("job", data)

        with self._warm_noop():
            r = self.client.get("/api/tts/cache/inspect?path=%s&ch=99" % path)
        self.assertEqual(r.status_code, 400)

        # start: model not ready → 503 with state, no job created. The state is
        # pinned: a warm-up started by an earlier test may still be running,
        # and this must not depend on how fast the suite got here.
        with self._warm_noop(),                 mock.patch.object(reader.ENGINE, "state", "loading"):
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "chapters": 1})
        self.assertEqual(r.status_code, 503)

        # bad payloads
        r = self.client.post("/api/tts/cache/start", json={"path": path, "ch": "x"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/tts/cache/start",
                             json={"path": path, "ch": 1, "voice": 42})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/tts/cache/start", json={"path": "nope.epub"})
        self.assertEqual(r.status_code, 400)
        # engine count: 0 = auto, 1..4 = fixed, anything else rejected
        for bad in ("x", -1, 5):
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "workers": bad})
            self.assertEqual(r.status_code, 400, bad)

        job = {"state": "running", "ch_now": 1, "chapters": 2,
               "pieces_done": 3, "pieces_total": 9, "chars_done": 30,
               "chars_total": 90, "eta": 5, "book": os.path.basename(path)}
        with self._warm_noop(), \
                mock.patch.object(reader.ENGINE, "start_cache",
                                  return_value=job) as start:
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1,
                                       "chapters": 999, "voice": "v1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["job"]["state"], "running")
        # chapters clamped to the end of the book; voice + book forwarded
        self.assertEqual(start.call_args.args[1:4], ("v1", 1, 1))
        self.assertEqual(start.call_args.kwargs["book"], os.path.basename(path))
        self.assertIsNone(start.call_args.kwargs["workers"])   # not asked → default

        with self._warm_noop(),                 mock.patch.object(reader.ENGINE, "start_cache",
                                  return_value=job) as start:
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "workers": 0})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(start.call_args.kwargs["workers"], 0)     # auto
        with self._warm_noop(),                 mock.patch.object(reader.ENGINE, "start_cache",
                                  return_value=job) as start:
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "workers": "3"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(start.call_args.kwargs["workers"], 3)     # numeric string ok

        # busy → 409
        with self._warm_noop(), \
                mock.patch.object(reader.ENGINE, "start_cache",
                                  side_effect=ValueError("busy")):
            r = self.client.post("/api/tts/cache/start", json={"path": path, "ch": 1})
        self.assertEqual(r.status_code, 409)

        # nothing is validated before the job starts: an untranslated range is
        # accepted and the job waits/skips chapter by chapter
        with self._warm_noop(), \
                mock.patch.object(reader.ENGINE, "start_cache",
                                  return_value=dict(job, waiting_chapter=2,
                                                    skipped_chapters=[])) as start:
            r = self.client.post("/api/tts/cache/start",
                                 json={"path": path, "ch": 1, "chapters": 1})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["job"]["waiting_chapter"], 2)
        self.assertNotIn("require_translated", start.call_args.kwargs)

        # status + stop + clear (mocked: never touch the real cache dir)
        with mock.patch.object(reader.ENGINE, "cache_status",
                               return_value={"job": job,
                                             "disk": {"files": 4, "bytes": 2048}}):
            r = self.client.get("/api/tts/cache/status")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["disk"]["files"], 4)

        stopped = dict(job, state="stopped")
        with mock.patch.object(reader.ENGINE, "stop_cache",
                               return_value={"job": stopped,
                                             "disk": {"files": 4, "bytes": 2048}}):
            r = self.client.post("/api/tts/cache/stop")
        self.assertEqual(r.get_json()["job"]["state"], "stopped")

        with mock.patch.object(reader.ENGINE, "clear_cache",
                               return_value={"job": None,
                                             "disk": {"files": 0, "bytes": 0}}):
            r = self.client.post("/api/tts/cache/clear")
        self.assertEqual(r.get_json()["disk"]["files"], 0)
        with mock.patch.object(reader.ENGINE, "clear_cache",
                               side_effect=ValueError("busy")):
            r = self.client.post("/api/tts/cache/clear")
        self.assertEqual(r.status_code, 409)

        # per-chapter delete: the reader panel manages single chapters
        deleted = {"ch": 2, "deleted": True, "bytes": 1024, "chapters": [],
                   "job": None, "disk": {"files": 2, "bytes": 1024}}
        with mock.patch.object(reader.ENGINE, "delete_cached_chapter",
                               return_value=dict(deleted)) as delete:
            r = self.client.post("/api/tts/cache/delete",
                                 json={"path": path, "ch": 2, "voice": "v1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["deleted"], True)
        self.assertEqual(delete.call_args.args[1], 2)
        self.assertEqual(delete.call_args.args[2], "v1")

        with mock.patch.object(reader.ENGINE, "delete_cached_chapter",
                               side_effect=ValueError("chapter 9 out of range")):
            r = self.client.post("/api/tts/cache/delete",
                                 json={"path": path, "ch": 9})
        self.assertEqual(r.status_code, 400)
        self.assertIn("out of range", r.get_json()["error"])

        r = self.client.post("/api/tts/cache/delete",
                             json={"path": path, "ch": "abc"})
        self.assertEqual(r.status_code, 400)

        # the old budget endpoint is gone — the cache is uncapped on purpose
        r = self.client.post("/api/tts/cache/limit",
                             json={"max_bytes": 1024})
        self.assertEqual(r.status_code, 404)

    def test_tts_stream_write_through_follows_open_chapter(self):
        """Loading a chapter sets the write-through target: streaming its
        paragraphs bundles one audio+index pair per chapter, and a second
        listen replays them with zero model calls."""
        import struct

        from webui import reader

        tmp = tempfile.mkdtemp(prefix="tts_writethrough_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        class _Stub:
            sample_rate = 48000

            def __init__(self):
                self.calls = []

            def infer(self, text, voice=None):
                self.calls.append(text)
                return [0.05] * 4800

        def frame_count(data):
            n, off = 0, 0
            while off < len(data):
                hl = struct.unpack(">I", data[off:off + 4])[0]
                off += 4 + hl
                wl = struct.unpack(">I", data[off:off + 4])[0]
                off += 4 + wl
                n += 1
            return n

        path = self._reader_epub(name="_test_writethrough.epub")
        stub = _Stub()
        eng = reader.ENGINE
        self.addCleanup(setattr, eng, "_book_ctx", None)
        with self._warm_noop(), \
                mock.patch.object(eng, "disk", reader.TTSChapterCache(tmp)), \
                mock.patch.object(eng, "_tts", stub), \
                mock.patch.object(eng, "state", "ready"), \
                mock.patch.object(eng, "default_voice", "v1"), \
                mock.patch.object(eng, "voices", [{"id": "v1", "label": "v1"}]):
            r = self.client.get("/api/reader/chapter?path=%s&n=1" % path)
            self.assertEqual(r.status_code, 200)
            text = r.get_json()["items"][0]["text"]

            r1 = self.client.post("/api/tts/stream",
                                  json={"text": text, "voice": "v1"})
            self.assertEqual(r1.status_code, 200)
            self.assertGreater(frame_count(r1.get_data()), 0)
            calls = len(stub.calls)
            self.assertGreater(calls, 0)

            files = [os.path.join(d, n)
                     for d, _s, ns in os.walk(tmp) for n in ns
                     if n.endswith((".mp3", ".json"))]
            self.assertEqual(len(files), 2,        # one pair for chapter 1
                             [os.path.basename(f) for f in files])

            # replay: same frames from the bundle, model untouched
            r2 = self.client.post("/api/tts/stream",
                                  json={"text": text, "voice": "v1"})
            self.assertEqual(len(stub.calls), calls)
            self.assertEqual(frame_count(r2.get_data()),
                             frame_count(r1.get_data()))

    def test_set_lang_sets_cookie(self):
        r = self.client.get("/set-lang/en?next=/books")
        self.assertEqual(r.status_code, 302)
        self.assertIn("lang=en", r.headers.get("Set-Cookie", ""))
        # Unsupported language is rejected.
        r2 = self.client.get("/set-lang/xx")
        self.assertEqual(r2.status_code, 400)






    def test_public_clients_are_403_and_tls_probes_stay_quiet(self):
        # The log showed an AWS scanner (18.116.101.220) reaching the port: a
        # TLS handshake answered with 400 "Bad request version" plus a line of
        # raw bytes. The UI holds provider keys (config.yaml), so (a) non-LAN
        # clients never get an answer at all, and (b) non-HTTP request lines
        # never reach the console log.
        r = self.client.get("/health",
                            environ_base={"REMOTE_ADDR": "18.116.101.220"})
        self.assertEqual(r.status_code, 403)
        r = self.client.get("/health", environ_base={"REMOTE_ADDR": "192.168.1.2"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 200)  # loopback

        # opt-out for a tunnel/VPN of the user's own
        os.environ["WEBUI_PUBLIC"] = "1"
        try:
            r = self.client.get("/health",
                                environ_base={"REMOTE_ADDR": "18.116.101.220"})
            self.assertEqual(r.status_code, 200)
        finally:
            os.environ.pop("WEBUI_PUBLIC", None)

        from webui.app import _ProbeQuietHandler

        h = object.__new__(_ProbeQuietHandler)
        h.client_address = ("18.116.101.220", 44321)
        h.address_string = lambda: "18.116.101.220"
        # a TLS ClientHello is not an HTTP request line -> logged nowhere
        h.requestline = "\x16\x03\x01\x00\xee\x01\x00\x00\xea\x03\x03ab"
        with self.assertNoLogs("werkzeug", level="INFO"):
            h.log("info", '"%s" %s %s', h.requestline, 400, "-")
            h.log("error", "code %s, message %s", 400,
                  "Bad request version ('À\\x14À')")
        # real requests keep their access log
        h.requestline = "GET /health HTTP/1.1"
        with self.assertLogs("werkzeug", level="INFO") as lm:
            h.log("info", '"%s" %s %s', "GET /health HTTP/1.1", 200, "15")
        self.assertIn("GET /health", lm.output[0])


    def test_job_detail_offers_the_translation_once_the_file_exists(self):
        """The detail payload points at the output, not the source book.

        A stopped or errored job already holds the chapters it finished; that
        file is what the UI offers to read."""
        out = os.path.join(self.tmp, "out.epub")
        with open(out, "wb") as f:
            f.write(b"PK")            # the file only has to exist
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": out}
        )
        job.status = "error"
        self.registry.save(job)

        payload = self.client.get(f"/api/jobs/{job.id}").get_json()["job"]
        self.assertTrue(payload["output_exists"])
        self.assertEqual(payload["params"]["output"], out)

        os.remove(out)
        payload = self.client.get(f"/api/jobs/{job.id}").get_json()["job"]
        self.assertFalse(payload["output_exists"], "a missing output must not be offered")

    def test_a_dead_running_job_can_be_resumed(self):
        """Reported: "cannot resume a running job c803063f".

        The subprocess worker had written "error" to the job JSON while this
        process's cached Job still said "running", so Resume answered 409 for a
        job the UI already showed as errored.
        """
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "error"
        job.error = "WebAI request timed out after 240s"
        self.registry.save(job)
        # Stale in-memory copy, exactly as the parent process keeps it.
        job.status = "running"
        job.error = None

        with mock.patch("pytb.runner.job_is_alive", return_value=False),              mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(started.call_count, 1)
        self.assertEqual(self.registry.get(job.id).status, "running")
        self.assertIsNone(self.registry.get(job.id).error)

    def test_resume_clears_a_stale_stop_request(self):
        """Reported: "job c803063f auto stop when click resume".

        The stop flag used to live only in the job JSON, which the worker
        rewrites with its own copy on every progress event. A stale copy told
        the fresh run to stop seconds after Resume, so the run is started from
        a clean stop state and the marker file is removed.
        """
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        self.registry.request_stop(job)
        job.status = "stopped"
        self.registry.save(job)
        self.assertTrue(os.path.exists(
            os.path.join(self.registry.job_dir, f"{job.id}.stop")))
        self.assertTrue(self.registry.get(job.id).stop_requested)

        with mock.patch("pytb.runner.job_is_alive", return_value=False),              mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(started.call_count, 1)
        self.assertFalse(os.path.exists(
            os.path.join(self.registry.job_dir, f"{job.id}.stop")))
        self.assertFalse(self.registry.get(job.id).stop_requested)
        meta = self.registry.load_meta(job.id)
        self.assertFalse(meta["stop_requested"])
        self.assertEqual(meta["status"], "running")


    def test_a_live_job_cannot_be_resumed(self):
        """A worker of this process that is still alive must still be refused."""
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        self.registry.save(job)

        with mock.patch("pytb.runner.job_is_alive", return_value=True),              mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 409)
        self.assertEqual(started.call_count, 0)

    def test_a_running_record_with_no_worker_is_taken_over(self):
        """Reported: "cannot resume a running job c803063f".

        The record is written by the worker, so a server that watched it die
        (or a second server sharing webui/jobs) reads "running" with nothing
        behind it. A record that has been silent for JOB_STALE_SECS and has no
        live PID belongs to no run: Resume takes it over.
        """
        import time as _time

        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        job.worker_pid = None
        self.registry.save(job)
        # Silence: both the record and its log are older than the threshold.
        stale = _time.time() - 3600
        for name in (f"{job.id}.json", f"{job.id}.log"):
            path = os.path.join(self.registry.job_dir, name)
            with open(path, "a", encoding="utf-8"):
                pass
            os.utime(path, (stale, stale))

        with mock.patch("pytb.runner.job_is_alive", return_value=False),                 mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(started.call_count, 1)
        self.assertEqual(self.registry.get(job.id).status, "running")

    def test_a_running_record_with_a_live_worker_pid_is_refused(self):
        """The PID in the record may belong to another server process, so the
        OS check wins over the local worker map: never start a second run."""
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        job.worker_pid = os.getpid()          # this process is alive
        self.registry.save(job)

        with mock.patch("pytb.runner.job_is_alive", return_value=False),                 mock.patch("webui.app.JOB_STALE_SECS", 0),                 mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 409)
        self.assertEqual(started.call_count, 0)
        body = r.get_json()
        self.assertIn("cannot resume a running job", body["error"])
        # The refusal carries the live state so a stale page can refresh.
        self.assertEqual(body["job"]["status"], "running")

    def test_a_recently_active_running_record_is_not_taken_over(self):
        """A slow API call is not a dead worker: silence must exceed the
        threshold before a "running" record is relabelled."""
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        self.registry.save(job)                # fresh mtime right now

        with mock.patch("pytb.runner.job_is_alive", return_value=False),                 mock.patch("pytb.runner.start_job") as started:
            r = self.client.post(f"/api/jobs/{job.id}/resume")

        self.assertEqual(r.status_code, 409)
        self.assertEqual(started.call_count, 0)


    def test_a_dead_running_job_can_be_deleted(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "error"
        self.registry.save(job)
        job.status = "running"          # stale in-memory copy

        with mock.patch("pytb.runner.job_is_alive", return_value=False):
            r = self.client.delete(f"/api/jobs/{job.id}")

        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertIsNone(self.registry.get(job.id))

    def test_registry_reload_reads_the_file_into_the_cached_job(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "error"
        job.error = "boom"
        job.progress = {"current_chapter": 269}
        self.registry.save(job)
        job.status = "running"
        job.error = None
        job.progress = {}

        reloaded = self.registry.reload(job.id)

        self.assertIs(reloaded, job)               # same object, refreshed state
        self.assertEqual(reloaded.status, "error")
        self.assertEqual(reloaded.error, "boom")
        self.assertEqual(reloaded.progress["current_chapter"], 269)

    def test_job_is_alive_tracks_thread_workers(self):
        import threading
        import pytb.runner as cr_mod

        cr_mod._THREADS.clear()
        self.addCleanup(cr_mod._THREADS.clear)
        self.assertFalse(cr_mod.job_is_alive("nope"))
        stop = threading.Event()
        t = threading.Thread(target=stop.wait, daemon=True)
        cr_mod._THREADS["t1"] = t
        t.start()
        try:
            self.assertTrue(cr_mod.job_is_alive("t1"))
        finally:
            stop.set()
            t.join(timeout=5)
        self.assertFalse(cr_mod.job_is_alive("t1"))


    def test_job_update_returns_persisted_payload_for_stopped_job(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "stopped"
        self.registry.save(job)

        response = self.client.patch(
            f"/api/jobs/{job.id}",
            json={"description": "resume later", "tts_disk_cache": True},
        )

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["job"]["id"], job.id)
        self.assertEqual(body["job"]["status"], "stopped")
        self.assertEqual(body["job"]["params"]["description"], "resume later")
        self.assertTrue(body["job"]["params"]["tts_disk_cache"])

    def test_a_job_carries_its_pre_cache_window(self):
        """New/edit job input: the chapters the TTS pre-render may cache."""
        with mock.patch("pytb.runner.start_job"):
            r = self.client.post("/api/jobs", json={
                "engine": "openai",
                "input": self.src,
                "output": self.out,
                "tts_disk_cache": True,
                "tts_precache_from": "5",
                "tts_precache_to": 9,
            })
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        job_id = r.get_json()["job"]["id"]
        params = r.get_json()["job"]["params"]
        self.assertEqual(params["tts_precache_from"], 5)
        self.assertEqual(params["tts_precache_to"], 9)

        job = self.registry.get(job_id)
        job.status = "stopped"
        self.registry.save(job)

        # The editor can move the window, and blanks mean "the whole book".
        r = self.client.patch(f"/api/jobs/{job_id}",
                              json={"tts_precache_from": 7, "tts_precache_to": ""})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        params = r.get_json()["job"]["params"]
        self.assertEqual(params["tts_precache_from"], 7)
        self.assertIsNone(params["tts_precache_to"])

        # An inverted window is refused instead of rendered as nothing.
        r = self.client.patch(f"/api/jobs/{job_id}",
                              json={"tts_precache_from": 9, "tts_precache_to": 3})
        self.assertEqual(r.status_code, 400)
        self.assertIn("tts_precache_to", r.get_json()["error"])

        with mock.patch("pytb.runner.start_job"):
            r = self.client.post("/api/jobs", json={
                "engine": "openai", "input": self.src, "output": self.out,
                "tts_precache_from": 4, "tts_precache_to": 2,
            })
        self.assertEqual(r.status_code, 400)
        self.assertIn("tts_precache_to", r.get_json()["error"])

    def test_a_job_created_with_segment_caps_can_be_edited(self):
        """Saving an edit used to fail with "unsupported job properties:
        segment_max_chars, segment_max_segments" — the caps are set when the
        job is created, so a job that carries them could never be saved."""
        job = self.registry.create({
            "engine": "openai",
            "input": self.src,
            "output": self.out,
            "segment_max_chars": 500,
            "segment_max_segments": 1,
        })
        job.status = "stopped"
        self.registry.save(job)

        r = self.client.patch(
            f"/api/jobs/{job.id}",
            json={"description": "edited", "segment_max_chars": 800,
                  "segment_max_segments": "2"},
        )
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        params = r.get_json()["job"]["params"]
        self.assertEqual(params["description"], "edited")
        self.assertEqual(params["segment_max_chars"], 800)
        self.assertEqual(params["segment_max_segments"], 2)

        # blank / 0 / junk falls back to the config default, as at creation
        r = self.client.patch(
            f"/api/jobs/{job.id}",
            json={"segment_max_chars": "", "segment_max_segments": 0},
        )
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        params = r.get_json()["job"]["params"]
        self.assertIsNone(params["segment_max_chars"])
        self.assertIsNone(params["segment_max_segments"])

    def test_an_unknown_job_property_is_still_rejected(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "stopped"
        self.registry.save(job)
        r = self.client.patch(f"/api/jobs/{job.id}",
                              json={"not_a_job_property": 1})
        self.assertEqual(r.status_code, 400)
        self.assertIn("unsupported job properties", r.get_json()["error"])
        # and the job is untouched
        self.assertNotIn("not_a_job_property",
                         self.registry.get(job.id).params)

    def test_job_state_endpoint_reads_persisted_progress(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "running"
        job.progress = {
            "total_chapters": 10,
            "current_chapter": 3,
            "last_completed": 2,
        }
        self.registry.save(job)

        r = self.client.get(f"/api/jobs/{job.id}/state")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        data = r.get_json()
        self.assertEqual(data["status"], "running")
        self.assertEqual(data["progress"]["current_chapter"], 3)

    def test_job_stream_sends_retry_and_terminal_events(self):
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        job.status = "done"
        job.progress = {"total_chapters": 2, "last_completed": 2}
        self.registry.save(job)

        r = self.client.get(f"/api/jobs/{job.id}/stream")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/event-stream", r.headers["Content-Type"])
        self.assertEqual(r.headers.get("Cache-Control"), "no-cache")
        body = r.get_data(as_text=True)
        self.assertIn("retry: 2000", body)
        self.assertIn('"type": "progress"', body)
        self.assertIn('"type": "end"', body)
        self.assertIn('"status": "done"', body)

    def test_job_rules_endpoint_scopes_to_a_chapter(self):
        """?chapter=N returns only the characters that chapter's analysis
        named (the full dictionary + every analysis is ~1MB of JSON)."""
        job = self.registry.create(
            {"engine": "openai", "input": self.src, "output": self.out}
        )
        rules_path = os.path.splitext(self.out)[0] + ".rules.json"
        with open(rules_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "characters": {
                        "Trần Trứ": {
                            "names": ["Trần Trứ"],
                            "calls": {"Hoàng Bách Hàm": "tôi - anh"},
                            "pronouns": {},
                            # quan hệ nằm trong nhân vật (schema gộp)
                            "relations": {
                                "Hoàng Bách Hàm": {
                                    "type": "người yêu",
                                    "label": "người yêu: xưng anh/em",
                                },
                                "Người lạ": "hàng xóm",
                            },
                            "notes": "",
                        },
                        "Hoàng Bách Hàm": {
                            "names": ["Hoàng Bách Hàm"],
                            "calls": {"Trần Trứ": "em - tôi"},
                            "pronouns": {},
                            "notes": "",
                        },
                        "Người lạ": {
                            "names": ["Người lạ"],
                            "calls": {},
                            "pronouns": {},
                            "notes": "",
                        },
                    },
                    "narration_defaults": {"Trần Trứ": "hắn"},
                    "fallback": "tôi - người khác",
                    "_chapter_analyses": {
                        "5": (
                            "1) Characters: Trần Trứ, Hoàng Bách Hàm\n"
                            "Trần Trứ -> Hoàng Bách Hàm: tôi - anh"
                        ),
                    },
                },
                fh,
                ensure_ascii=False,
            )

        # Full payload (no chapter) — unchanged behaviour.
        data = self.client.get(f"/api/jobs/{job.id}/rules").get_json()
        self.assertEqual(
            set(data["characters"]),
            {"Trần Trứ", "Hoàng Bách Hàm", "Người lạ"},
        )
        self.assertIsNone(data["meta"]["chapter"])
        self.assertEqual(data["meta"]["total_characters"], 3)
        self.assertIn("5", data["analyses"])
        # relationships travel inside their character, never as a sibling key
        self.assertNotIn("relations", data)
        rels = data["characters"]["Trần Trứ"]["relations"]
        self.assertEqual(rels["Hoàng Bách Hàm"]["type"], "người yêu")
        # a bare string written by hand is normalised on load
        self.assertEqual(
            rels["Người lạ"], {"type": "hàng xóm", "label": "hàng xóm"}
        )
        self.assertEqual(data["characters"]["Hoàng Bách Hàm"].get("relations", {}), {})

        # Scoped payload: only chapter 5's characters + only its analysis.
        data = self.client.get(f"/api/jobs/{job.id}/rules?chapter=5").get_json()
        self.assertEqual(set(data["characters"]), {"Trần Trứ", "Hoàng Bách Hàm"})
        self.assertNotIn("Người lạ", data["characters"])
        # a returned character keeps its whole relationship profile
        self.assertIn(
            "Hoàng Bách Hàm", data["characters"]["Trần Trứ"]["relations"]
        )
        self.assertEqual(data["meta"]["chapter"], 5)
        self.assertEqual(data["meta"]["returned_characters"], 2)
        self.assertTrue(data["meta"]["has_analysis"])
        self.assertEqual(set(data["analyses"]), {"5"})
        self.assertEqual(data["fallback"], "tôi - người khác")

        # A chapter never analysed → empty subset, but still a well-formed 200.
        data = self.client.get(f"/api/jobs/{job.id}/rules?chapter=999").get_json()
        self.assertEqual(data["characters"], {})
        self.assertEqual(data["analyses"], {})
        self.assertFalse(data["meta"]["has_analysis"])
        self.assertEqual(data["meta"]["total_characters"], 3)

        # Bad chapter parameter is rejected, not silently ignored.
        r = self.client.get(f"/api/jobs/{job.id}/rules?chapter=abc")
        self.assertEqual(r.status_code, 400)

        # Unknown job stays a 404.
        self.assertEqual(self.client.get("/api/jobs/nope/rules").status_code, 404)



    def test_create_and_run_job(self):
        job_id = self._post_job({
                "engine": "openai",
                "input": self.src,
                "output": self.out,
                "from_chapter": "1",
                "to_chapter": "1",
                "from_lang": "EN",
                "to_lang": "VI",
        })

        # Wait for the background runner to finish.
        job = None
        for _ in range(100):
            job = self.registry.get(job_id)
            if job and job.status in ("done", "error", "stopped"):
                break
            time.sleep(0.1)

        self.assertIsNotNone(job)
        self.assertEqual(job.status, "done", job.error)
        self.assertTrue(os.path.exists(self.out))

        # Output contains the stubbed translation.
        out_book = epub.read_epub(self.out)
        found = False
        for item in out_book.get_items():
            content = getattr(item, "content", b"")
            text = content.decode("utf-8", "ignore") if isinstance(content, bytes) else content
            if "Xin chào" in text:
                found = True
        self.assertTrue(found)

        # Job view page renders.
        rv = self.client.get(f"/api/jobs/{job_id}")
        self.assertEqual(rv.status_code, 200)

    def test_stop_aborts_job_early(self):
        # An EPUB with several paragraphs -> several chunks. A slow engine gives
        # the test time to click Stop between chunks; the job must abort early
        # (not translate every chunk) instead of running to completion.
        import time as _time

        book = epub.EpubBook()
        book.set_identifier("webui-stop")
        book.set_title("Stop Test")
        book.set_language("en")
        paras = "".join(
            f"<p>Hello world sample text number {i}</p>" for i in range(5)
        )
        ch = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
        ch.content = ("<html><body>" + paras + "</body></html>").encode("utf-8")
        book.add_item(ch)
        book.spine = ["nav", "ch1.xhtml"]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub_path = os.path.join(self.tmp, "stop.epub")
        out_path = os.path.join(self.tmp, "stop.out.epub")
        epub.write_epub(epub_path, book, {})

        captured = {}

        class SlowEngine(TranslationEngine):
            def supports_batch(self):
                return False

            def __init__(self):
                super().__init__(from_lang="EN", to_lang="VI")
                self.calls = 0

            def translate(self, text):
                self.calls += 1
                _time.sleep(0.6)
                return text.replace("Hello", "Xin chào")

        def make_engine(*a, **k):
            eng = SlowEngine()
            captured["eng"] = eng
            return eng

        import pytb.job as job_mod

        self._orig_build = job_mod.build_engine
        job_mod.build_engine = make_engine

        try:
            job_id = self._post_job({
                    "engine": "openai",
                    "input": epub_path,
                    "output": out_path,
                    "from_chapter": "1",
                    "to_chapter": "1",
                    "from_lang": "EN",
                    "to_lang": "VI",
            })

            # Click Stop almost immediately, while the first chunk is translating.
            self.client.post(f"/api/jobs/{job_id}/stop")

            job = None
            for _ in range(100):
                job = self.registry.get(job_id)
                if job and job.status in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)

            self.assertIsNotNone(job)
            self.assertEqual(job.status, "stopped")
            # Stop fired before the later chunks ran (<= 1 chunk translated).
            self.assertLessEqual(captured["eng"].calls, 1)
        finally:
            job_mod.build_engine = self._orig_build

    def test_job_monitoring_events(self):
        # A finished job must have emitted chunk_progress events and recorded
        # live monitoring data (API timing + current chunk diff) into progress.
        job_id = self._post_job({
                "engine": "openai",
                "input": self.src,
                "output": self.out,
                "from_chapter": "1",
                "to_chapter": "1",
                "from_lang": "EN",
                "to_lang": "VI",
        })

        job = None
        for _ in range(100):
            job = self.registry.get(job_id)
            if job and job.status in ("done", "error", "stopped"):
                break
            time.sleep(0.1)
        self.assertEqual(job.status, "done", job.error)

        events = [e for e in job.events if e[0] == "chunk_progress"]
        self.assertTrue(events, "expected at least one chunk_progress event")
        self.assertEqual(events[-1][1]["index"], events[-1][1]["total"])

        api = job.progress.get("api")
        self.assertIsNotNone(api)
        self.assertGreater(api["calls"], 0)
        self.assertGreaterEqual(api["total_ms"], 0.0)

        cc = job.progress.get("current_chunk")
        self.assertIsNotNone(cc)
        self.assertIn("Hello", cc["source"])
        self.assertIn("Xin chào", cc["translated"])

        # word-level diff must be attached to the current chunk
        diff = cc.get("diff")
        self.assertIsNotNone(diff)
        self.assertIn("lines", diff)
        self.assertIn("added_words", diff)
        self.assertIn("removed_words", diff)
        self.assertGreater(diff["added_words"], 0)

        # structure + koboSpan coverage must be attached too
        struct = cc.get("structure")
        self.assertIsNotNone(struct)
        self.assertIn("same", struct)
        self.assertIn("tag_diff", struct)
        self.assertIn("coverage", struct)
        self.assertIn("missing", struct["coverage"])
        self.assertIn("total_source", struct["coverage"])
        self.assertGreater(struct["source_tags"], 0)
        self.assertIsInstance(struct["same"], bool)

    def test_job_monitoring_failed_chunk(self):
        # A chunk whose model output drops HTML tags must surface on the live
        # monitor with status="failed" (so a dropped koboSpan would be visible),
        # while the job still finishes (give-up returns the original chunk).
        import pytb.job as job_mod
        import pytb.translator as translator_mod

        orig_build = job_mod.build_engine
        job_mod.build_engine = lambda *a, **k: BadStructureEngine()
        self.addCleanup(lambda: setattr(job_mod, "build_engine", orig_build))

        # Keep the retry loop short so the (always-failing) chunk gives up fast.
        orig_default = translator_mod.DEFAULT_MAX_TRIES
        translator_mod.DEFAULT_MAX_TRIES = 2
        self.addCleanup(
            lambda: setattr(translator_mod, "DEFAULT_MAX_TRIES", orig_default)
        )

        # The structural guard lives in the chunk pipeline, so this job runs
        # with segment mode off (in segment mode the model never sees markup,
        # which is why tags cannot be dropped in the first place).
        legacy_config = os.path.join(self.tmp, "legacy-config.yaml")
        with open(legacy_config, "w", encoding="utf-8") as fh:
            fh.write("translation:\n  segment_translation:\n    enabled: false\n")

        job_id = self._post_job({
                "engine": "openai",
                "input": self.src,
                "output": self.out,
                "from_chapter": "1",
                "to_chapter": "1",
                "from_lang": "EN",
                "to_lang": "VI",
                "config_path": legacy_config,
        })

        job = None
        for _ in range(100):
            job = self.registry.get(job_id)
            if job and job.status in ("done", "error", "stopped"):
                break
            time.sleep(0.1)
        self.assertEqual(job.status, "done", job.error)

        # at least one chunk_progress event reported the failed attempt
        failed_events = [
            e
            for e in job.events
            if e[0] == "chunk_progress"
            and (e[1].get("stats") or {}).get("current_chunk", {}).get("status") == "failed"
        ]
        self.assertTrue(failed_events, "expected a chunk_progress with status=failed")
        cc = failed_events[-1][1]["stats"]["current_chunk"]
        self.assertEqual(cc["status"], "failed")
        self.assertIsNotNone(cc.get("error"))
        # the persisted current chunk also reflects the failure
        self.assertEqual(
            (job.progress.get("current_chunk") or {}).get("status"), "failed"
        )

    def test_stream_sends_tail_only_and_keeps_disk_file(self):
        # A huge on-disk log must not flood the monitor: a fresh stream sends
        # only the newest LOG_TAIL_LINES, while the disk file stays complete.
        import json

        from pytb.registry import LOG_TAIL_LINES

        job = self.registry.create({"engine": "openai"})
        log_path = self.registry._log_path(job.id)
        total = LOG_TAIL_LINES + 200
        with open(log_path, "w", encoding="utf-8") as f:
            for i in range(total):
                f.write(f"line-{i:05d}\n")
        job.status = "done"
        self.registry.save(job)

        r = self.client.get(f"/api/jobs/{job.id}/stream")
        self.assertEqual(r.status_code, 200)
        received = []
        for raw in r.get_data(as_text=True).splitlines():
            if not raw.startswith("data: "):
                continue
            payload = json.loads(raw[len("data: "):])
            # The tail may arrive as single `line` events or batched
            # `log_batch` events (SSE batching keeps the monitor fast).
            if "line" in payload:
                received.append(payload["line"])
            elif payload.get("type") == "log_batch":
                received.extend(payload.get("lines") or [])
        self.assertEqual(len(received), LOG_TAIL_LINES)
        self.assertEqual(received[0], f"line-{total - LOG_TAIL_LINES:05d}")
        self.assertEqual(received[-1], f"line-{total - 1:05d}")

        # disk file untouched (full history kept)
        with open(log_path, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), total)

    def test_stale_running_job_marked_interrupted(self):
        # A job persisted as "running" (or "queued") belongs to a previous
        # process that is now dead; on load it must become "interrupted" so the
        # UI reflects reality instead of showing a stuck "running".
        import json as _json
        from pytb.registry import JobRegistry

        tmp = tempfile.mkdtemp()
        running_meta = {
            "id": "abc12345",
            "created_at": time.time(),
            "status": "running",
            "params": {"engine": "openai", "input": "x.epub", "output": "y.epub"},
            "progress": {},
            "result": None,
            "error": None,
            "stop_requested": False,
        }
        with open(os.path.join(tmp, "abc12345.json"), "w", encoding="utf-8") as f:
            _json.dump(running_meta, f)

        reg = JobRegistry(tmp)
        self.assertEqual(reg.get("abc12345").status, "interrupted")

        # A completed job must be left untouched.
        done_meta = dict(running_meta)
        done_meta["id"] = "def67890"
        done_meta["status"] = "done"
        with open(os.path.join(tmp, "def67890.json"), "w", encoding="utf-8") as f:
            _json.dump(done_meta, f)

        reg2 = JobRegistry(tmp)
        self.assertEqual(reg2.get("def67890").status, "done")

    def test_resume_stopped_job(self):
        # Stop a job almost immediately, then press Resume: the resumed run must
        # pick the same job back up and finish it (continuing from the checkpoint)
        # rather than being stuck. Per-chapter checkpoint-skip is covered by
        # test_job_core.TestRunTranslationCore.test_checkpoint_written_and_resume.
        import time as _time
        import pytb.job as job_mod

        book = epub.EpubBook()
        book.set_identifier("webui-resume")
        book.set_title("Resume Test")
        book.set_language("en")
        ch1 = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
        ch1.content = b"<html><body><p>Hello world chapter one text</p></body></html>"
        ch2_paras = "".join(
            f"<p>Hello world chapter two number {i}</p>" for i in range(4)
        )
        ch2 = epub.EpubHtml(title="Ch2", file_name="ch2.xhtml", lang="en")
        ch2.content = ("<html><body>" + ch2_paras + "</body></html>").encode("utf-8")
        book.add_item(ch1)
        book.add_item(ch2)
        book.spine = ["nav", "ch1.xhtml", "ch2.xhtml"]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub_path = os.path.join(self.tmp, "resume.epub")
        out_path = os.path.join(self.tmp, "resume.out.epub")
        epub.write_epub(epub_path, book, {})

        captured = {}

        class FastEngine(TranslationEngine):
            def supports_batch(self):
                return False

            def __init__(self):
                super().__init__(from_lang="EN", to_lang="VI")
                self.calls = 0

            def translate(self, text):
                self.calls += 1
                return text.replace("Hello", "Xin chào")

        def make_engine(*a, **k):
            eng = FastEngine()
            captured["eng"] = eng
            return eng

        self._orig_build = job_mod.build_engine
        try:
            job_mod.build_engine = make_engine
            job_id = self._post_job({
                    "engine": "openai",
                    "input": epub_path,
                    "output": out_path,
                    "from_chapter": "1",
                    "to_chapter": "2",
                    "from_lang": "EN",
                    "to_lang": "VI",
            })

            # Click Stop immediately (before the first chunk is translated).
            self.client.post(f"/api/jobs/{job_id}/stop")
            for _ in range(100):
                job = self.registry.get(job_id)
                if job and job.status in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)
            self.assertEqual(job.status, "stopped")
            self.assertEqual(captured["eng"].calls, 0)  # aborted before translating

            # Resume: the same job must continue and finish the translation.
            r = self.client.post(f"/api/jobs/{job_id}/resume")
            self.assertEqual(r.status_code, 200)
            for _ in range(100):
                job = self.registry.get(job_id)
                if job and job.status in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)
            self.assertEqual(job.status, "done")
            self.assertTrue(os.path.exists(out_path))
            # The resumed run actually translated the remaining chapters.
            self.assertGreater(captured["eng"].calls, 0)
            import zipfile

            with zipfile.ZipFile(out_path) as zf:
                names = [n for n in zf.namelist() if n.endswith("ch1.xhtml")]
                ch1_content = zf.read(names[0]).decode("utf-8") if names else ""
            self.assertIn("Xin chào", ch1_content)
        finally:
            job_mod.build_engine = self._orig_build

    def test_subprocess_stop(self):
        # The worker runs in a real multiprocessing.Process; pressing Stop must
        # terminate() it instantly and mark the job "stopped". The child's
        # finally block does not run on terminate(), so the app finalizes the
        # status from the persisted JSON.
        import time as _time
        import pytb.runner as cr_mod

        book = epub.EpubBook()
        book.set_identifier("webui-subproc")
        book.set_title("Subproc Stop Test")
        book.set_language("en")
        paras = "".join(
            f"<p>Hello world sample text number {i}</p>" for i in range(5)
        )
        ch = epub.EpubHtml(title="Ch1", file_name="ch1.xhtml", lang="en")
        ch.content = ("<html><body>" + paras + "</body></html>").encode("utf-8")
        book.add_item(ch)
        book.spine = ["nav", "ch1.xhtml"]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        epub_path = os.path.join(self.tmp, "subproc.epub")
        out_path = os.path.join(self.tmp, "subproc.out.epub")
        epub.write_epub(epub_path, book, {})

        saved = cr_mod._USE_PROCESS
        cr_mod._USE_PROCESS = True
        try:
            job = self.registry.create(
                {
                    "engine": "openai",
                    "input": epub_path,
                    "output": out_path,
                    "config_path": None,
                    "from_chapter": 1,
                    "to_chapter": 1,
                    "from_lang": "EN",
                    "to_lang": "VI",
                }
            )
            # Inject the engine directly so the spawned child does not need to
            # build a real (networked) engine.
            cr_mod.start_job(self.registry, job, engine=_SubprocSlowEngine())

            # Wait until the subprocess worker is actually alive.
            for _ in range(100):
                proc = cr_mod._PROCS.get(job.id)
                if proc is not None and proc.is_alive():
                    break
                _time.sleep(0.05)

            # Keep a reference: job_stop pops it from _PROCS after terminating.
            proc = cr_mod._PROCS.get(job.id)
            rv = self.client.post(f"/api/jobs/{job.id}/stop")
            self.assertEqual(rv.status_code, 200)

            if proc is not None:
                proc.join(timeout=5)
                self.assertFalse(proc.is_alive(), "subprocess worker was not terminated")

            # Status must end as "stopped", not stuck "running".
            for _ in range(100):
                meta = self.registry.load_meta(job.id)
                if meta and meta.get("status") in ("done", "error", "stopped"):
                    break
                _time.sleep(0.1)
            self.assertEqual(self.registry.load_meta(job.id)["status"], "stopped")
        finally:
            cr_mod._USE_PROCESS = saved





    # -- per-chapter view --------------------------------------------------
    def test_job_chapters_lists_the_book_with_checkpoint_progress(self):
        """The chapter table answers "which chapter is 232" and "is it done".

        Rows come from the EPUB's own chapter index, while the translated flag
        comes from the checkpoint file -- which outlives the job record, so a
        restarted server does not lose it.
        """
        job_id = self._post_job({
            "engine": "openai",
            "input": self.src,
            "output": self.out,
            "from_chapter": "1",
            "to_chapter": "1",
        })
        with open(f"{self.out}.checkpoint.json", "w", encoding="utf-8") as f:
            json.dump({
                "input": self.src,
                "output": self.out,
                "last_completed_chapter": 1,
                "to_chapter": 2,
                "completed": False,
            }, f)

        rv = self.client.get(f"/api/jobs/{job_id}/chapters")
        self.assertEqual(rv.status_code, 200)
        data = rv.get_json()
        self.assertTrue(data["chapters"], "the test EPUB has one chapter")
        first = data["chapters"][0]
        self.assertEqual(first["n"], 1)
        self.assertTrue(first["translated"])
        self.assertGreater(first["chars"], 0)
        self.assertEqual(data["last_completed"], 1)
        self.assertEqual(data["total"], len(data["chapters"]))
        self.assertIsNone(data["error"])

    def test_job_chapters_unknown_job_is_404(self):
        rv = self.client.get("/api/jobs/nope/chapters")
        self.assertEqual(rv.status_code, 404)
        self.assertEqual(rv.get_json()["error"], "job not found")

    def test_job_chapters_survives_a_missing_book(self):
        """A deleted or moved EPUB must not break the job page: 200, no rows."""
        job_id = self._post_job({
            "engine": "openai",
            "input": self.src,
            "output": self.out,
            "from_chapter": "1",
            "to_chapter": "1",
        })
        os.remove(self.src)
        rv = self.client.get(f"/api/jobs/{job_id}/chapters")
        self.assertEqual(rv.status_code, 200)
        data = rv.get_json()
        self.assertEqual(data["chapters"], [])
        self.assertEqual(data["last_completed"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
