"""Reader API: chapters, TOC, search, annotations, state, lookup."""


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


class ReaderTests(WebUITestCase):
    def test_lookup_endpoint_maps_lookup_error_to_502(self):
        from webui import lookup as lk_mod

        with mock.patch(
            "webui.lookup.explain",
            side_effect=lk_mod.LookupError("no provider"),
        ):
            r = self.client.post("/api/reader/lookup", json={"text": "từ"})
        self.assertEqual(r.status_code, 502)
        self.assertIn("no provider", r.get_json()["error"])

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

    def test_lookup_endpoint_validates_text(self):
        self.assertEqual(
            self.client.post("/api/reader/lookup", json={"text": ""}).status_code, 400
        )
        self.assertEqual(
            self.client.post("/api/reader/lookup", json={}).status_code, 400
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

    def test_a_repeated_question_is_answered_from_the_cache(self):
        """Re-selecting the same sentence must not cost a second model call."""
        seen = {}
        lk = self._patch_lookup_urlopen(seen)
        calls = []
        inner = lk.urllib.request.urlopen

        def counting(*a, **k):
            calls.append(1)
            return inner(*a, **k)

        lk.urllib.request.urlopen = counting
        self.addCleanup(setattr, lk.urllib.request, "urlopen", inner)
        cfg = {"gemini": {"api_key": "AIza", "model": "g"}}

        first = lk.explain(cfg, "hạ hạ", "ngữ cảnh")
        again = lk.explain(cfg, "hạ hạ", "ngữ cảnh")
        self.assertEqual(first["result"], again["result"])
        self.assertTrue(again["cached"])
        self.assertFalse(first.get("cached"))
        self.assertEqual(len(calls), 1)          # one upstream call for two asks

        # Context is part of the question: a different sentence is a new ask.
        lk.explain(cfg, "hạ hạ", "ngữ cảnh khác")
        self.assertEqual(len(calls), 2)

        # "Tra lại" must reach the model even though the answer is on disk.
        refreshed = lk.explain(cfg, "hạ hạ", "ngữ cảnh", refresh=True)
        self.assertEqual(len(calls), 3)
        self.assertFalse(refreshed.get("cached"))

    def test_the_lookup_cache_never_breaks_a_lookup(self):
        """A cache directory that cannot be written is not a lookup failure."""
        seen = {}
        lk = self._patch_lookup_urlopen(seen)
        cfg = {"gemini": {"api_key": "AIza", "model": "g"}}
        blocked = os.path.join(self.tmp, "cache", "lookup")
        with open(os.path.join(self.tmp, "cache"), "w", encoding="utf-8"):
            pass                                 # a *file* where the folder goes
        out = lk.explain(cfg, "chữ", "")
        self.assertEqual(out["result"], "nghĩa là …")
        self.assertFalse(os.path.exists(blocked))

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

    def test_lookup_no_usable_provider_raises(self):
        from webui import lookup as lk_mod

        with self.assertRaises(lk_mod.LookupError):
            lk_mod.explain({"openai": {"api_key": ""}}, "từ")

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

    def test_annotation_across_paragraphs_keeps_one_part_per_block(self):
        path = self._reader_epub("_test_reader_ann_parts.epub")
        sidecar = os.path.splitext(path)[0] + ".ann.json"
        self.addCleanup(lambda: os.path.exists(sidecar) and os.remove(sidecar))

        parts = [
            {"item": 1, "quote": "Đoạn thứ nhất", "pre": "", "post": " có chữ"},
            {"item": 2, "quote": "Đoạn thứ hai", "pre": "khác. ", "post": ""},
        ]
        r = self.client.post(
            "/api/reader/annotations",
            json={
                "path": path,
                "ann": {"ch": 1, "quote": "Đoạn thứ nhất\nĐoạn thứ hai", "parts": parts, "color": "yellow"},
            },
        )
        self.assertEqual(r.status_code, 201)
        ann = r.get_json()
        self.assertEqual(len(ann["parts"]), 2)
        self.assertEqual([part["item"] for part in ann["parts"]], [1, 2])
        # Legacy fields point at the edges so an older client still works.
        self.assertEqual(ann["item"], 1)
        self.assertEqual(ann["quote"], "Đoạn thứ nhất\nĐoạn thứ hai")

        # Unknown keys inside a part are dropped, and empty parts are skipped.
        r = self.client.post(
            "/api/reader/annotations",
            json={
                "path": path,
                "ann": {
                    "ch": 1,
                    "quote": "x",
                    "parts": [
                        {"item": 1, "quote": "một", "junk": "dropped"},
                        {"item": 2, "quote": "   "},
                        {"item": 3, "quote": "ba"},
                    ],
                },
            },
        )
        self.assertEqual(r.status_code, 201)
        ann = r.get_json()
        self.assertEqual([part["quote"] for part in ann["parts"]], ["một", "ba"])
        self.assertNotIn("junk", ann["parts"][0])

        # A long multi-paragraph selection is not refused for exceeding the
        # single-quote cap: each part is capped instead.
        long_parts = [{"item": i, "quote": "c" * 400} for i in range(6)]
        r = self.client.post(
            "/api/reader/annotations",
            json={"path": path, "ann": {"ch": 1, "quote": "dài", "parts": long_parts}},
        )
        self.assertEqual(r.status_code, 201)
        self.assertEqual(len(r.get_json()["parts"]), 6)

        # Still one annotation, still deletes by id.
        r = self.client.get("/api/reader/annotations?path=" + path)
        self.assertEqual(len(r.get_json()["anns"]), 3)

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

    def test_reader_search_has_no_total_cap(self):
        """A name that fills chapter 1 must not hide chapter 40.

        The old default (200 hits, 8 per chapter) stopped the scan mid-book, so
        every later chapter looked empty and the panel said "(đã giới hạn)".
        """
        from ebooklib import epub as _epub

        book = _epub.EpubBook()
        book.set_identifier("_test_reader_search_cap")
        book.set_title("Cap")
        book.set_language("en")
        dense = "".join(f"<p>apple {i} and apple again</p>" for i in range(150))
        ch1 = _epub.EpubHtml(title="Dense", file_name="c1.xhtml", lang="en")
        ch1.content = ("<html><body>" + dense + "</body></html>").encode("utf-8")
        ch40 = _epub.EpubHtml(title="Last", file_name="c40.xhtml", lang="en")
        ch40.content = b"<html><body><p>one apple at the end</p></body></html>"
        book.add_item(ch1)
        book.add_item(ch40)
        book.spine = ["nav", "c1.xhtml", "c40.xhtml"]
        book.add_item(_epub.EpubNcx())
        book.add_item(_epub.EpubNav())
        # Reader paths are validated against the project root, so the fixture
        # lives there (same as `_reader_multi_epub`) instead of self.tmp.
        path = os.path.join(PROJECT_ROOT, "_test_reader_search_cap.epub")
        _epub.write_epub(path, book, {})
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))

        r = self.client.get("/api/reader/search?path=" + path + "&q=apple")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(data["total"], 301)  # 2 * 150 + 1, nothing dropped
        self.assertFalse(data["truncated"])
        rows = {row["n"]: row for row in data["chapters"]}
        self.assertEqual(set(rows), {1, 2}, "the last chapter must be reported")
        self.assertEqual(rows[2]["count"], 1)

        # snippets per chapter stay bounded (8) even though the count is exact
        self.assertEqual(len(rows[1]["hits"]), 8)
        r = self.client.get("/api/reader/search?path=" + path + "&q=apple&per=1")
        rows = {row["n"]: row for row in r.get_json()["chapters"]}
        self.assertEqual(len(rows[1]["hits"]), 1)
        self.assertEqual(rows[1]["count"], 300)

        # an explicit max still truncates, for callers that ask for a preview
        r = self.client.get("/api/reader/search?path=" + path + "&q=apple&max=5")
        data = r.get_json()
        self.assertEqual(data["total"], 5)
        self.assertTrue(data["truncated"])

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

    def test_bookmarks_of_two_devices_are_a_union_not_a_replacement(self):
        """`bookmarks` is a list, so "last writer wins" would delete the other
        device's marks on the next position save. They union by id."""
        from webui import reader as _reader

        path = self._reader_epub("_test_reader_bookmarks.epub")
        side = _reader.state_path_for(path)
        self.addCleanup(lambda: os.path.exists(side) and os.remove(side))

        desktop = [{"id": "a", "ch": 3, "item": 12, "sc": 0.42, "at": 100},
                   {"ch": 5, "at": 90}]          # no id: derived from ch/item
        r = self.client.put("/api/reader/state",
                            json={"path": path, "state": {"bookmarks": desktop}})
        self.assertEqual(r.status_code, 200)
        rows = self.client.get("/api/reader/state?path=" + path).get_json()["bookmarks"]
        self.assertEqual([row["id"] for row in rows], ["a", "5:None"])
        self.assertEqual(rows[0]["item"], 12)
        self.assertAlmostEqual(rows[0]["sc"], 0.42)

        # The phone adds one and saves its own list; the desktop's stay.
        phone = [{"id": "b", "ch": 9, "at": 200}]
        self.client.put("/api/reader/state",
                        json={"path": path, "state": {"bookmarks": phone}})
        rows = self.client.get("/api/reader/state?path=" + path).get_json()["bookmarks"]
        self.assertEqual([row["id"] for row in rows], ["b", "a", "5:None"])

        # Removing one is asked for by id: a plain union would keep it, because
        # "not mentioned" has to mean "owned by the other device".
        self.client.put("/api/reader/state",
                        json={"path": path, "state": {"unbookmark": ["b"]}})
        rows = self.client.get("/api/reader/state?path=" + path).get_json()["bookmarks"]
        self.assertEqual([row["id"] for row in rows], ["a", "5:None"])
        self.assertNotIn("unbookmark", self.client.get("/api/reader/state?path=" + path).get_json())

        # Nonsense is dropped, not stored: a bookmark without a chapter cannot
        # be jumped to, and an overflowing note is trimmed instead of rejected.
        self.client.put("/api/reader/state", json={"path": path, "state": {"bookmarks": [
            {"id": "c", "ch": "x"}, {"id": "d", "ch": 2, "note": "n" * 500},
        ]}})
        rows = self.client.get("/api/reader/state?path=" + path).get_json()["bookmarks"]
        ids = [row["id"] for row in rows]
        self.assertNotIn("c", ids)
        note = next(row for row in rows if row["id"] == "d")["note"]
        self.assertEqual(len(note), 200)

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

    def test_the_chapter_document_links_its_own_font_stylesheet(self):
        """@font-face does not cross documents, so the iframe needs its own sheet.

        The reader sets `--rd-fam` on the iframe's <html>, but a *name* is all
        that is: without @font-face rules inside that document the browser falls
        back to Cambria and the typeface picker looks broken. The rules live in a
        single generated stylesheet (one cached file instead of ~12 kB of CSS
        repeated in every chapter), and the two copies must stay identical —
        tools/fonts/build_fonts.py writes both from one manifest.
        """
        from bs4 import BeautifulSoup as Soup

        from webui.reader_page import FONT_STYLESHEET, _build_page

        doc = _build_page(Soup("<p>một đoạn</p>", "html.parser"), "T", "vi")
        self.assertIn(f'<link href="{FONT_STYLESHEET}" rel="stylesheet"/>', doc)
        self.assertIn("style-src 'self' 'unsafe-inline'", doc, "the CSP has to allow it")

        front = os.path.join(PROJECT_ROOT, "frontend")
        with open(os.path.join(front, "src", "fonts.css"), encoding="utf-8") as handle:
            shell = handle.read()
        reader_css = os.path.join(front, "public", FONT_STYLESHEET.lstrip("/"))
        with open(reader_css, encoding="utf-8") as handle:
            reader = handle.read()

        pattern = re.compile(r'@font-face\s*\{[^}]*?font-family:\s*"?([^";}]+)"?')
        shell_families = set(pattern.findall(shell))
        reader_families = set(pattern.findall(reader))
        self.assertGreaterEqual(len(shell_families), 20, "the picker offers a lot of faces")
        self.assertEqual(shell_families, reader_families, "the picker and the chapter disagree")

        files = set(re.findall(r"url\(\"/fonts/([\w-]+\.woff2)\"\)", reader))
        missing = sorted(
            name for name in files
            if not os.path.exists(os.path.join(front, "public", "fonts", name))
        )
        self.assertEqual(missing, [], "a face points at a file the build does not ship")

    def test_reader_paragraph_gap_is_relative_to_the_line_height(self):
        """A fixed 0.8em gap is 0.45 lines on a 1.78 body — paragraphs merged.

        The gap is a setting (`--rd-gap`, in line-heights) and so is the
        first-line indent; both must reach the reader's own stylesheet, because
        the parent document cannot style inside the sandboxed iframe.
        """
        from webui.reader_page import _INJECT_CSS

        self.assertIn("--rd-gap:0.75", _INJECT_CSS)
        self.assertIn("calc(var(--rd-gap) * var(--rd-lh) * 1em)", _INJECT_CSS)
        self.assertIn("text-indent:var(--rd-indent)", _INJECT_CSS)
        self.assertIn("--rd-indent:0px", _INJECT_CSS)
        self.assertNotIn("p{margin:0 0 .8em}", _INJECT_CSS)
