"""Shared fixtures for the web API tests.

One base class, so a test module only declares its own tests: the temp EPUB, the
stubbed engine, an isolated job registry and the thread worker are what every
one of them needs, and they used to be a 3 700-line file's class body.
"""

import atexit
import base64
import io
import json
import os
import re
import threading
import time
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import app_env

# Importing webui.app constructs the default registry, which relabels any
# "running" jobs on disk as interrupted. Keep that away from the real jobs
# directory when a user is translating while tests run.
_TEST_JOB_DIR = tempfile.mkdtemp(prefix="pytb-test-jobs-")
atexit.register(shutil.rmtree, _TEST_JOB_DIR, ignore_errors=True)
os.environ["PYTB_JOB_DIR"] = _TEST_JOB_DIR

from ebooklib import epub

from pytb.engines.base import TranslationEngine
from webui import app as webui_app

app_env.use_fake_build(webui_app)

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


class _SubprocEngine(TranslationEngine):
    """Fast, picklable engine for the "does a spawned worker really run?" test."""

    def supports_batch(self):
        return False

    def __init__(self):
        super().__init__(from_lang="EN", to_lang="VI")

    def translate(self, text):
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


def _fake_take(text, secs_per_word=0.16, tail=0.30, sr=48000):
    """Fake model output shaped like a real take: speech, then the silence
    tail a finished reading ends on.

    Both halves matter. Duration has to grow with the text, or a long piece
    looks truncated; and the tail has to be there, or a constant tone is
    indistinguishable from a take that was cut off mid syllable (see
    ``pytb.tts.split._ends_abruptly``) and the engine re-renders every piece.
    """
    words = max(1, len(str(text).split()))
    body = int(sr * secs_per_word * words)
    quiet = int(sr * tail)
    return [0.05] * body + [0.0] * quiet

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


class WebUITestCase(unittest.TestCase):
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

        # The lookup answers are cached in `var/cache/lookup`; a test that asked
        # a question would otherwise write into the user's cache (and read a
        # cached answer written by an earlier run, in another order).
        import pytb.paths as paths_mod
        self._orig_cache_dir = paths_mod.CACHE_DIR
        paths_mod.CACHE_DIR = os.path.join(self.tmp, "cache")
        self.addCleanup(setattr, paths_mod, "CACHE_DIR", self._orig_cache_dir)


    def tearDown(self):
        import pytb.job as job_mod
        import pytb.discord_notifier as dn_mod

        job_mod.build_engine = self._orig_build
        dn_mod.DiscordNotifier.send_translation_completed = self._orig_discord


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
                return _fake_take(text)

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

