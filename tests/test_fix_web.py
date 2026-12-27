"""Regressions in the web layer: saved notes, visitors, uploads, bad input."""

import builtins
import errno
import json
import os
import sys
import types
import unittest
import zipfile
from unittest import mock

from tests.web_support import WebUITestCase, _make_epub, webui_app
from pytb import paths, users
from webui import music, outbound, rate_limit, reader, reader_book, reader_page, sidecar

PUBLIC = "203.0.113.9"
_OPF = (
    '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
    'unique-identifier="i"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
    '<dc:identifier id="i">x</dc:identifier><dc:title>T</dc:title><dc:language>en'
    "</dc:language>%s</metadata><manifest>%s</manifest><spine>%s</spine></package>"
)
_CONTAINER = (
    '<?xml version="1.0"?><container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile '
    'full-path="OEBPS/c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
)


def write_book(path, bodies, extra=None, manifest="", meta="", nav=None):
    """A hand-written EPUB: ebooklib would tidy up what these tests need odd."""
    items = "".join(
        f'<item id="c{i}" href="c{i}.xhtml" media-type="application/xhtml+xml"/>'
        for i in range(len(bodies)))
    refs = "".join(f'<itemref idref="c{i}"/>' for i in range(len(bodies)))
    files = dict(extra or {})
    if nav:
        items += ('<item id="nav" href="nav.xhtml" properties="nav" '
                  'media-type="application/xhtml+xml"/>')
        refs = '<itemref idref="nav"/>' + refs
        files["nav.xhtml"] = nav
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", _CONTAINER)
        archive.writestr("OEBPS/c.opf", _OPF % (meta, items + manifest, refs))
        for i, body in enumerate(bodies):
            archive.writestr(
                f"OEBPS/c{i}.xhtml",
                f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{body}</body></html>')
        for name, data in files.items():
            archive.writestr("OEBPS/" + name, data)


def locked(path):
    """``open`` that fails for ``path``, as an antivirus holding it would."""
    real = builtins.open

    def fake(file, *args, **kwargs):
        if str(file) == path:
            raise PermissionError(errno.EACCES, "in use", path)
        return real(file, *args, **kwargs)

    return mock.patch.object(builtins, "open", fake)


class FixWebCase(WebUITestCase):
    """The shared fixture with the temp folder as the project."""

    def setUp(self):
        super().setUp()
        patches = [
            mock.patch.object(webui_app, "PROJECT_ROOT", self.tmp),
            mock.patch.object(webui_app, "READING_STATS_PATH",
                              os.path.join(self.tmp, "stats.json")),
            mock.patch.object(paths, "USERS_PATH", os.path.join(self.tmp, "users.json")),
            mock.patch.object(sidecar.time, "sleep"),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        rate_limit.reset()
        self.addCleanup(rate_limit.reset)

    def annotate(self, client=None, **kwargs):
        return (client or self.client).post("/api/reader/annotations", json={
            "path": self.src,
            "ann": {"ch": 1, "item": 0, "quote": "Hello", "color": "yellow"},
        }, **kwargs)


class SavedNotes(FixWebCase):
    def test_a_locked_file_never_becomes_an_empty_one(self):
        self.assertEqual(self.annotate().status_code, 201)
        notes = reader.ann_path_for(self.src)
        with locked(notes):
            self.assertEqual(self.annotate().status_code, 503)
            listing = self.client.get("/api/reader/annotations", query_string={"path": self.src})
            self.assertEqual(listing.status_code, 503)
        self.assertEqual(len(reader.load_anns(self.src)), 1)

    def test_a_locked_state_keeps_its_bookmarks(self):
        reader.update_state(self.src, {"bookmarks": [{"id": "a", "ch": 1, "at": 1}]})
        with locked(reader.state_path_for(self.src)):
            saved = self.client.put("/api/reader/state", json={
                "path": self.src, "state": {"pos": {"ch": 1}}})
            self.assertEqual(saved.status_code, 500)
        self.assertEqual(len(reader.load_state(self.src)["bookmarks"]), 1)

    def test_a_damaged_file_is_copied_before_it_is_replaced(self):
        notes = reader.ann_path_for(self.src)
        with open(notes, "w", encoding="utf-8") as handle:
            handle.write('{"anns": [{"id": "old"')
        self.assertEqual(self.annotate().status_code, 201)
        kept = [name for name in os.listdir(self.tmp) if ".corrupt-" in name]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(self.tmp, kept[0]), encoding="utf-8") as handle:
            self.assertIn('"old"', handle.read())

    def test_reading_time_survives_a_locked_file(self):
        body = {"device": "phone", "days": {"2026-01-01": 60}, "books": {}}
        self.assertEqual(self.client.post("/api/reading/sync", json=body).status_code, 200)
        with locked(webui_app.READING_STATS_PATH):
            self.assertEqual(
                self.client.post("/api/reading/sync", json=body).status_code, 503)
        with open(webui_app.READING_STATS_PATH, encoding="utf-8") as handle:
            self.assertIn("2026-01-01", handle.read())

    def test_state_values_other_code_cannot_read_are_refused(self):
        for state in ({"pos": "chapter 3"}, {"pos": ["x"]}, {"pos": {"ch": float("inf")}}):
            answer = self.client.put("/api/reader/state",
                                     json={"path": self.src, "state": state})
            self.assertEqual(answer.status_code, 400, state)
        odd = self.client.put("/api/reader/state", json={
            "path": self.src, "state": {"bookmarks": [{"id": "a", "ch": 1, "at": [1]}]}})
        self.assertEqual(odd.status_code, 200)


class Visitors(FixWebCase):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"PYTB_ALLOW_REMOTE": "1"})
        env.start()
        self.addCleanup(env.stop)

    def outside(self, method, path, **kwargs):
        return self.client.open(path, method=method,
                                environ_base={"REMOTE_ADDR": PUBLIC}, **kwargs)

    def test_a_stranger_cannot_write_or_read_the_owners_notes(self):
        self.assertEqual(self.annotate().status_code, 201)
        refused = self.annotate(environ_base={"REMOTE_ADDR": PUBLIC})
        self.assertEqual(refused.status_code, 401)
        seen = self.outside("GET", "/api/reader/annotations", query_string={"path": self.src})
        self.assertEqual(seen.json["anns"], [])

    def test_a_signed_in_reader_has_notes_of_their_own(self):
        self.annotate()
        users.create_user("khách", "mật khẩu 1", users.READER)
        login = self.outside("POST", "/api/auth/login",
                             json={"name": "khách", "password": "mật khẩu 1"})
        self.assertEqual(login.status_code, 200)
        self.assertEqual(self.annotate(environ_base={"REMOTE_ADDR": PUBLIC}).status_code, 201)
        state = {"path": self.src, "state": {"pos": {"ch": 1}}}
        self.assertEqual(self.outside("PUT", "/api/reader/state", json=state).status_code, 200)
        self.assertEqual(self.outside("POST", "/api/reading/sync", json={
            "device": "d", "days": {"2026-01-01": 5}, "books": {}}).status_code, 200)
        self.assertEqual(len(reader.load_anns(self.src)), 1, "the owner's notes changed")
        self.assertEqual(reader.load_state(self.src), {}, "the owner's place moved")
        self.assertFalse(os.path.exists(webui_app.READING_STATS_PATH))
        mine = self.outside("GET", "/api/reader/annotations", query_string={"path": self.src})
        self.assertEqual(len(mine.json["anns"]), 1)

    def test_listening_is_allowed_but_the_audio_cache_is_not(self):
        # Empty text: refused by the route itself, before any model is loaded.
        self.assertEqual(self.outside("POST", "/api/tts/stream", json={}).status_code, 400)
        self.assertEqual(self.outside("POST", "/api/tts/cache/stop").status_code, 401)

    def test_a_flood_from_outside_is_slowed_down_and_the_lan_is_not(self):
        limit = rate_limit.RULES["tts"][0]
        codes = {self.outside("POST", "/api/tts/stream", json={}).status_code
                 for _ in range(limit)}
        self.assertEqual(codes, {400})
        blocked = self.outside("POST", "/api/tts/stream", json={})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)
        self.assertEqual(self.client.post("/api/tts/stream", json={}).status_code, 400)

    def test_login_attempts_are_counted_per_visitor_behind_a_proxy(self):
        def attempt(address):
            return self.client.post("/api/auth/login", json={"name": "a", "password": "b"},
                                    headers={"X-Forwarded-For": address}).status_code

        with mock.patch.dict(os.environ, {"PYTB_TRUST_PROXY": "1"}):
            for _ in range(rate_limit.RULES["login"][0] + 1):
                last = attempt(PUBLIC)
            self.assertEqual(last, 429)
            self.assertEqual(attempt("198.51.100.7"), 401)

    def test_a_non_ascii_token_is_wrong_not_a_crash(self):
        with mock.patch.dict(os.environ, {webui_app.TOKEN_ENV: "secret"}):
            answer = self.client.get("/api/jobs", query_string={"token": "mật"})
        self.assertEqual(answer.status_code, 401)


class BookContent(FixWebCase):
    def test_an_svg_cover_cannot_run_as_a_page(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        write_book(self.src, ["<p>x</p>"], {"cover.svg": svg},
                   '<item id="pic" href="cover.svg" media-type="image/svg+xml"/>',
                   '<meta name="cover" content="pic"/>')
        cover = self.client.get("/api/books/cover", query_string={"path": self.src})
        image = self.client.get("/api/reader/image",
                                query_string={"path": self.src, "src": "OEBPS/cover.svg"})
        for answer in (cover, image):
            self.assertEqual(answer.status_code, 200)
            self.assertIn(b"<script>", answer.data)  # the book's file, not our placeholder
            self.assertIn("default-src 'none'", answer.headers["Content-Security-Policy"])
            self.assertEqual(answer.headers["X-Content-Type-Options"], "nosniff")

    def test_stylesheet_urls_name_the_book(self):
        css = reader_book._rewrite_css_urls(
            '@import "more.css"; @import url(b.css); p{background:url("a b.png")}'
            " i{background:url(data:image/png;base64,AA)}", "OEBPS", "C:\\sách.epub")
        suffix = "&path=C%3A%5Cs%C3%A1ch.epub"
        self.assertIn(f'@import url("/api/reader/res?ref=OEBPS/more.css{suffix}")', css)
        self.assertIn(f'@import url("/api/reader/res?ref=OEBPS/b.css{suffix}")', css)
        self.assertIn(f'url("/api/reader/res?ref=OEBPS/a%20b.png{suffix}")', css)
        self.assertIn("data:image/png;base64,AA", css)

    def test_a_drawn_cover_page_keeps_its_picture(self):
        write_book(self.src, [
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 6 8" '
            'xmlns:xlink="http://www.w3.org/1999/xlink">'
            '<image width="6" height="8" xlink:href="c.png"/></svg>'], {"c.png": b"x"})
        page = self.client.get("/api/reader/doc", query_string={"path": self.src, "n": 1})
        text = page.get_data(as_text=True)
        # The browser restores the case ("viewBox") while parsing.
        self.assertIn('viewbox="0 0 6 8"', text.lower())
        self.assertRegex(text, r"<image[^>]+href=\"[^\"]*c\.png")

    def test_a_plain_heading_does_not_steal_its_first_chapter(self):
        nav = ('<html xmlns="http://www.w3.org/1999/xhtml" '
               'xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol>'
               '<li><span>Part One</span><ol><li><a href="c0.xhtml">First</a></li>'
               '<li><a href="c1.xhtml">Second</a></li></ol></li></ol></nav></body></html>')
        write_book(self.src, ["<p>no heading</p>", "<p>none</p>"], nav=nav)
        toc = self.client.get("/api/reader/toc", query_string={"path": self.src}).json["toc"]
        self.assertEqual(toc[0]["title"], "Part One")
        self.assertIsNone(toc[0]["n"])
        self.assertEqual([node["title"] for node in toc[0]["children"]], ["First", "Second"])

    def test_a_gap_in_the_checkpoint_is_not_translated(self):
        checkpoint = {"output": self.out, "last_completed_chapter": 9,
                      "from_chapter": 5, "to_chapter": 9}
        _make_epub(self.out)
        with open(self.out + ".checkpoint.json", "w", encoding="utf-8") as handle:
            json.dump(checkpoint, handle)
        job = self.registry.create({"input": self.src, "output": self.out,
                                    "from_chapter": 5, "to_chapter": 9})
        rows = [{"n": n, "title": "", "chars": 1} for n in range(1, 10)]
        with mock.patch("webui.api.jobs.book_store.list_chapters", return_value=rows,
                        create=True):
            answer = self.client.get(f"/api/jobs/{job.id}/chapters").json
        done = {row["n"]: row["translated"] for row in answer["chapters"]}
        self.assertFalse(done[1])
        doc = reader_book.BookDoc.__new__(reader_book.BookDoc)
        doc.path = self.out
        with mock.patch.object(reader_book.BookDoc, "chapter_is_translated",
                               return_value=False):
            self.assertFalse(doc.chapter_ready(4))
            self.assertTrue(doc.chapter_ready(5))

    def test_a_broken_book_answers_json(self):
        with open(self.src, "wb") as handle:
            handle.write(b"PK\x03\x04 nope")
        answer = self.client.get("/api/books/preview",
                                 query_string={"path": self.src, "chapter": 1})
        self.assertEqual(answer.status_code, 422)
        self.assertIn("error", answer.json)


class BadInput(FixWebCase):
    def test_an_array_body_is_a_400_everywhere(self):
        for method, path in (("POST", "/api/jobs"), ("PUT", "/api/reader/state"),
                             ("PUT", "/api/config"), ("POST", "/api/music/bulk-delete"),
                             ("POST", "/api/tts/cache/start")):
            answer = self.client.open(path, method=method, json=[1])
            self.assertEqual(answer.status_code, 400, path)
            self.assertTrue(answer.is_json, path)

    def test_a_job_may_not_overwrite_its_source_or_invert_its_range(self):
        base = {"engine": "openai", "input": self.src, "output": self.out}
        for change in ({"output": self.src}, {"output": self.src.upper()[:-5] + ".epub"},
                       {"from_chapter": 5, "to_chapter": 2}, {"from_chapter": 0}):
            if change.get("output", "") != self.src and os.name != "nt" and "output" in change:
                continue  # another file on a case-sensitive disk
            answer = self.client.post("/api/jobs", json={**base, **change})
            self.assertEqual(answer.status_code, 400, change)

    def test_the_language_link_stays_on_this_site(self):
        for target in ("//evil.example", "/\\evil.example", "https://evil.example", "/\t/evil"):
            answer = self.client.get("/set-lang/en", query_string={"next": target})
            self.assertEqual(answer.headers["Location"], "/", target)
        kept = self.client.get("/set-lang/en", query_string={"next": "/books?q=a"})
        self.assertEqual(kept.headers["Location"], "/books?q=a")

    def test_settings_change_only_what_was_sent(self):
        config = {"translation": {"openai_batch": True}, "openai": {"model": "m"}}
        saved = []
        with mock.patch.object(webui_app, "load_config", return_value=config), \
                mock.patch.object(webui_app, "save_config_dict", saved.append):
            broken = self.client.put("/api/config/settings", data="{",
                                     content_type="application/json")
            self.assertEqual(broken.status_code, 400)
            self.assertEqual(saved, [])
            ok = self.client.put("/api/config/settings", json={"values": {}})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(saved, [config])

    def test_disguised_private_endpoints_are_refused(self):
        for url in ("http://2852039166/", "http://127.1/v1", "http://0x7f.1/", "http://localhost./",
                    "http://metadata.google.internal./", "http://[::ffff:169.254.169.254]/",
                    "http://10.0.0.1.nip.io/", "http://api.example:99999/"):
            self.assertIsNotNone(outbound._endpoint_problem(url, set()), url)
        self.assertIsNone(outbound._endpoint_problem("https://api.openai.com/v1", set()))
        self.assertIsNone(
            outbound._endpoint_problem("http://127.0.0.1:8080/v1", {"127.0.0.1:8080"}))

    def test_reading_time_must_be_finite_and_the_newest_days_win(self):
        days = {f"{2020 + i // 336}-{i // 28 % 12 + 1:02d}-{i % 28 + 1:02d}": 60
                for i in range(500)}
        days["2030-01-01"] = float("inf")
        answer = self.client.post("/api/reading/sync", json={
            "device": "d", "days": days,
            "books": {"b": {"seconds": 5, "chapters": "x", "lastReadAt": float("inf")}}})
        self.assertEqual(answer.status_code, 200)
        with open(webui_app.READING_STATS_PATH, encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("Infinity", text)
        self.assertIn(max(day for day in days if day != "2030-01-01"), text)
        self.assertNotIn(min(days), text)


class StopKeepsProgress(FixWebCase):
    def test_stop_does_not_write_back_the_progress_of_the_launch(self):
        job = self.registry.create({"input": self.src, "output": self.out})
        job.status = "running"
        self.registry.save(job)
        path = self.registry._meta_path(job.id)
        with open(path, encoding="utf-8") as handle:
            meta = json.load(handle)
        meta["progress"] = {"last_completed": 7}
        meta["worker_pid"] = -1  # another process
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(meta, handle)
        runner = types.SimpleNamespace(
            request_hard_stop=lambda _jid: types.SimpleNamespace(join=lambda timeout: None),
            _PROCS={})
        with mock.patch.object(webui_app, "core_runner", runner):
            from webui.api import jobs as jobs_api
            with mock.patch.object(jobs_api, "_live_job", return_value=job):
                answer = self.client.post(f"/api/jobs/{job.id}/stop")
        self.assertEqual(answer.status_code, 200)
        saved = self.registry.load_meta(job.id)
        self.assertEqual(saved["status"], "stopped")
        self.assertEqual(saved["progress"]["last_completed"], 7)


class ResumeOnce(FixWebCase):
    def setUp(self):
        super().setUp()
        self.job = self.registry.create({"input": self.src, "output": self.out})
        self.job.status = "stopped"
        self.registry.save(self.job)
        self.url = f"/api/jobs/{self.job.id}/resume"
        self.started = []
        self.fail_start = False

        def start_job(registry, job, engine=None):
            if self.fail_start:
                raise OSError("no more processes")
            # Like the real one, keeps the claim for as long as the run lives.
            self.started.append(job.id)

        patch = mock.patch.object(webui_app.core_runner, "start_job", start_job)
        patch.start()
        self.addCleanup(patch.stop)

    def test_concurrent_resumes_start_one_worker(self):
        import threading
        from pytb.registry import JobRegistry
        # Two servers sharing the folder, four requests each. Reading the status
        # waits for everyone, so all of them see "stopped" before any claims.
        servers = [self.registry, JobRegistry(self.registry.job_dir)]
        gate = threading.Barrier(8, timeout=20)
        from webui.api import jobs as jobs_api
        from webui import runtime
        local = threading.local()
        codes = []
        real = jobs_api._takeover_stale_run

        def wait_for_all(job):
            real(job)
            gate.wait()
            return False

        def resume(server):
            local.registry = server
            codes.append(webui_app.app.test_client().post(self.url).status_code)

        with mock.patch.object(jobs_api, "_takeover_stale_run", wait_for_all), \
                mock.patch.object(runtime, "registry", lambda: local.registry):
            threads = [threading.Thread(target=resume, args=(servers[i % 2],))
                       for i in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        self.assertEqual(sorted(codes), [200] + [409] * 7)
        self.assertEqual(self.started, [self.job.id])

    def test_a_worker_of_another_server_refuses_the_resume(self):
        path = self.registry._meta_path(self.job.id)
        with open(path, encoding="utf-8") as handle:
            meta = json.load(handle)
        meta.update(status="running", worker_pid=os.getpid())
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(meta, handle)
        os.utime(path, (1, 1))  # silent for longer than the stale limit
        answer = self.client.post(self.url)
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json["job"]["status"], "running")
        self.assertEqual(self.started, [])

    def test_a_worker_that_cannot_start_leaves_the_job_resumable(self):
        self.fail_start = True
        with self.assertRaises(OSError):
            self.client.post(self.url)
        self.assertEqual(self.registry.load_meta(self.job.id)["status"], "stopped")
        self.fail_start = False
        self.assertEqual(self.client.post(self.url).status_code, 200)


class Music(FixWebCase):
    def setUp(self):
        super().setUp()
        folder = os.path.join(self.tmp, "music")
        os.makedirs(folder)
        for patch in (mock.patch.object(music, "MUSIC_DIR", folder),
                      mock.patch.object(music, "INDEX_FILE", os.path.join(folder, "library.json")),
                      mock.patch.object(music, "_probe_duration", return_value=None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.folder = folder
        self.addCleanup(music._import_jobs.clear)

    def add(self, name):
        with open(os.path.join(self.folder, name), "wb") as handle:
            handle.write(b"ID3")

    def test_playlist_titles_follow_the_video_not_the_order(self):
        class Downloader:
            def __init__(self, opts):
                self.template = opts["outtmpl"]

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def extract_info(self, _url, download):
                for video in ("zz", "aa", "orphan"):
                    name = self.template.replace("%(id)s", video).replace("%(ext)s", "mp3")
                    with open(name, "wb") as handle:
                        handle.write(b"ID3")
                return {"id": "list", "title": "The list", "entries": [
                    {"id": "zz", "title": "Zed"}, None, {"id": "gone", "title": "Failed"},
                    {"id": "aa", "title": "Ay"}]}

        music._import_jobs["j"] = {"id": "j", "playlist": True, "state": "queued",
                                   "_cancel": music.threading.Event()}
        with mock.patch.dict(sys.modules, {"yt_dlp": types.SimpleNamespace(YoutubeDL=Downloader)}), \
                mock.patch.object(music.shutil, "which", return_value="ffmpeg-not-used"):
            music._run_import("j", "https://youtube.com/playlist?list=x")
        self.assertEqual(music._import_jobs["j"]["state"], "done", music._import_jobs["j"])
        self.assertEqual({track["title"] for track in music.list_tracks()},
                         {"Zed", "Ay", "orphan"})

    def test_a_locked_index_keeps_titles(self):
        self.add("a.mp3")
        track = music.list_tracks()[0]
        music.update_track(track["id"], title="Mine", favorite=True)
        with locked(music.INDEX_FILE):
            self.assertEqual(self.client.get("/api/music").status_code, 503)
        self.assertEqual(music.list_tracks()[0]["title"], "Mine")

    def test_bulk_delete_reports_the_file_in_use(self):
        self.add("a.mp3")
        self.add("b.mp3")
        ids = {track["title"]: track["id"] for track in music.list_tracks()}
        real = os.remove

        def remove(path):
            if path.endswith("a.mp3"):
                raise PermissionError("in use")
            real(path)

        with mock.patch.object(music.os, "remove", remove):
            answer = self.client.post("/api/music/bulk-delete", json={"ids": list(ids.values())})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json["deleted"], 1)
        self.assertEqual(answer.json["failed"][0]["id"], ids["a"])

    def test_an_upload_may_exceed_the_general_body_limit(self):
        import io
        with mock.patch.dict(webui_app.app.config, {"MAX_CONTENT_LENGTH": 100}):
            song = {"file": (io.BytesIO(b"ID3" + b"x" * 500), "song.mp3")}
            self.assertEqual(self.client.post("/api/music/upload", data=song).status_code, 201)
        with mock.patch.object(music, "MAX_UPLOAD_BYTES", -1024 * 1024 + 100):
            song = {"file": (io.BytesIO(b"ID3" + b"x" * 500), "song.mp3")}
            refused = self.client.post("/api/music/upload", data=song)
        self.assertEqual(refused.status_code, 413)
        self.assertTrue(refused.is_json)


if __name__ == "__main__":
    unittest.main()
