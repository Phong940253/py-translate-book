"""Library API: cards, filters, paging, covers, previews."""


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

from ebooklib import epub

from pytb.engines.base import TranslationEngine
from webui import app as webui_app

from tests.web_support import (  # noqa: F401  (shared fixtures)
    PROJECT_ROOT,
    BadStructureEngine,
    StubEngine,
    WebUITestCase,
    _FakeBookDoc,
    _make_epub,
    _make_epub_with_cover,
    _PNG,
    _SubprocSlowEngine,
)


class LibraryTests(WebUITestCase):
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

    def test_api_library_json_locale(self):
        self._temp_library()
        payload = self.client.get("/api/library?lang=en").get_json()
        self.assertEqual(payload["locale"], "en")
        done = [g for g in payload["groups"] if g["rank"] == "done"][0]
        self.assertEqual(done["rank_label"], "Done")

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
