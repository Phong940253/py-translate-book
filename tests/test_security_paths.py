"""Pre-publish hardening: paths, job ids, cross-site writes, tokens, SSRF.

Each test names the attack it stops. The old code failed all of them: a
backslash plus ".." read config.yaml, a traversal job id deleted any .json,
and any website could POST to an empty-body endpoint from the reader's browser.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import app_env
from webui import app as webui_app
from pytb.registry import JobRegistry

app_env.use_fake_build(webui_app)

BASE_CFG = {
    "openai": {"api_key": "sk-old", "model": "gpt-4o-mini"},
    "webai": {"base_url": "http://127.0.0.1:8080"},
}


def _epub_bytes() -> bytes:
    """A tiny file with the right suffix; path checks never parse it."""
    return b"PK\x03\x04not-a-real-epub"


class SecurityPaths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pytb-sec-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.app = webui_app.app
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

        self.job_dir = os.path.join(self.tmp, "jobs")
        os.makedirs(self.job_dir, exist_ok=True)
        patcher = mock.patch.object(webui_app, "registry", JobRegistry(self.job_dir))
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- arbitrary file read ------------------------------------------------

    def test_images_refuses_traversal(self):
        """GET /images/..\\..\\config.yaml used to return the provider keys."""
        # The same layout as the project: the file sits two folders above.
        pictures = os.path.join(self.tmp, "images", "generated")
        os.makedirs(pictures)
        with open(os.path.join(self.tmp, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write("openai:\n  api_key: sk-secret\n")
        patcher = mock.patch.object(webui_app, "ILLUSTRATION_DIR", pictures)
        patcher.start()
        self.addCleanup(patcher.stop)
        for attack in (
            "..\\..\\config.yaml",
            "../../config.yaml",
            "..%5C..%5Cconfig.yaml",
            "..\\..\\..\\..\\Windows\\win.ini",
        ):
            r = self.client.get("/images/" + attack)
            self.assertEqual(r.status_code, 404, attack)
            self.assertNotIn(b"api_key", r.get_data(), attack)

    def test_images_serves_a_real_picture(self):
        os.makedirs(webui_app.ILLUSTRATION_DIR, exist_ok=True)
        picture = os.path.join(webui_app.ILLUSTRATION_DIR, "_sec_probe.png")
        with open(picture, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")
        self.addCleanup(lambda: os.path.exists(picture) and os.remove(picture))
        self.assertEqual(self.client.get("/images/_sec_probe.png").status_code, 200)
        # Only images: the same folder with another suffix is refused.
        text = os.path.join(webui_app.ILLUSTRATION_DIR, "_sec_probe.txt")
        with open(text, "w", encoding="utf-8") as fh:
            fh.write("nope")
        self.addCleanup(lambda: os.path.exists(text) and os.remove(text))
        self.assertEqual(self.client.get("/images/_sec_probe.txt").status_code, 404)

    def test_download_refuses_secrets_and_traversal(self):
        outside = os.path.join(self.tmp, "outside.txt")
        with open(outside, "w", encoding="utf-8") as fh:
            fh.write("OUTSIDE")
        root = webui_app.PROJECT_ROOT
        for attack in (
            root + "\\..\\outside.txt",
            root + "\\config.yaml",
            root + "/../outside.txt",
        ):
            r = self.client.get("/download", query_string={"path": attack})
            self.assertEqual(r.status_code, 400, attack)
            self.assertNotIn(b"OUTSIDE", r.get_data())
            self.assertNotIn(b"api_key", r.get_data())

    def test_download_serves_an_epub_inside_the_project(self):
        target = os.path.join(webui_app.PROJECT_ROOT, "_sec_probe.epub")
        with open(target, "wb") as fh:
            fh.write(_epub_bytes())
        self.addCleanup(lambda: os.path.exists(target) and os.remove(target))
        r = self.client.get("/download", query_string={"path": target})
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers.get("Content-Disposition", ""))

    # -- job ids ------------------------------------------------------------

    def test_traversal_job_id_cannot_delete_a_file(self):
        """DELETE /api/jobs/..\\probe used to remove any .json on the disk."""
        victim = os.path.join(self.tmp, "probe.json")
        with open(victim, "w", encoding="utf-8") as fh:
            json.dump({"id": "probe"}, fh)
        r = self.client.delete("/api/jobs/" + "..\\probe")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(os.path.exists(victim))

    def test_traversal_job_id_is_not_readable(self):
        for path in ("/api/jobs/" + "..\\probe", "/api/jobs/%2E%2E%5Cprobe/state",
                     "/api/jobs/" + "..\\probe/stream"):
            self.assertEqual(self.client.get(path).status_code, 400, path)

    def test_registry_itself_refuses_a_bad_id(self):
        registry = JobRegistry(self.job_dir)
        with self.assertRaises(ValueError):
            registry._meta_path("..\\probe")
        with self.assertRaises(ValueError):
            registry._log_path("..\\probe")
        with self.assertRaises(ValueError):
            registry._stop_path("..\\probe")

    # -- job paths ----------------------------------------------------------

    def _create_job(self, **params):
        payload = {"engine": "openai", "input": params.pop("input")}
        payload.update(params)
        with mock.patch.object(webui_app, "load_config", return_value=copy.deepcopy(BASE_CFG)), \
                mock.patch.object(webui_app, "list_supported_engines", return_value=["openai"]), \
                mock.patch.object(webui_app.core_runner, "start_job"):
            return self.client.post("/api/jobs", json=payload)

    def test_job_create_refuses_a_non_epub_input(self):
        r = self._create_job(input="C:\\Windows\\win.ini")
        self.assertEqual(r.status_code, 400)
        self.assertIn("epub", r.get_json()["error"])

    def test_job_create_refuses_output_outside_the_allowed_folders(self):
        book = os.path.join(self.tmp, "book.epub")
        with open(book, "wb") as fh:
            fh.write(_epub_bytes())
        r = self._create_job(input=book, output="C:\\Windows\\evil.epub")
        self.assertEqual(r.status_code, 400)
        self.assertIn("output", r.get_json()["error"])

    def test_job_create_refuses_a_config_path_outside_the_project(self):
        book = os.path.join(self.tmp, "book.epub")
        with open(book, "wb") as fh:
            fh.write(_epub_bytes())
        r = self._create_job(input=book, config_path="C:\\Windows\\win.ini")
        self.assertEqual(r.status_code, 400)
        self.assertIn("config_path", r.get_json()["error"])

    def test_job_create_still_accepts_a_normal_book(self):
        book = os.path.join(self.tmp, "book.epub")
        with open(book, "wb") as fh:
            fh.write(_epub_bytes())
        r = self._create_job(input=book, output=os.path.join(self.tmp, "book.out.epub"))
        self.assertEqual(r.status_code, 201, r.get_json())

    # -- cross-site writes --------------------------------------------------

    def test_cross_site_post_is_refused(self):
        r = self.client.post("/api/tts/cache/stop",
                             headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/tts/cache/stop",
                             headers={"Sec-Fetch-Site": "same-site"})
        self.assertEqual(r.status_code, 403)
        # A form post from another origin sends Origin but no Sec-Fetch-Site on
        # older browsers; the host check still refuses it.
        r = self.client.post("/api/tts/cache/stop",
                             headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        # The app's own UI keeps working.
        r = self.client.post("/api/tts/cache/stop",
                             headers={"Sec-Fetch-Site": "same-origin",
                                      "Origin": "http://localhost"})
        self.assertEqual(r.status_code, 200)

    def test_the_app_shell_may_write_from_its_own_origin(self):
        """The Android bundle is served from https://localhost, so its writes are
        cross-site by the browser's own rules (Sec-Fetch-Site: cross-site, Origin
        host != Host). Read aloud is a POST; refusing it made the app look fine
        until you pressed play."""
        shell = {"Sec-Fetch-Site": "cross-site",
                 "Origin": "https://localhost",
                 "Host": "192.168.1.96:5000"}
        r = self.client.post("/api/tts/cache/stop", headers=shell)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.headers.get("Access-Control-Allow-Origin"), "https://localhost")
        # Everything else is still refused, including a page that merely claims
        # to be local.
        self.assertEqual(self.client.post("/api/tts/cache/stop", headers={
            **shell, "Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.client.post("/api/tts/cache/stop", headers={
            **shell, "Origin": "https://localhost.evil.example"}).status_code, 403)
        self.assertEqual(self.client.post("/api/tts/cache/stop", headers={
            **shell, "Origin": "http://10.0.2.2:5000"}).status_code, 403)

    def test_reads_are_never_blocked_by_the_origin_check(self):
        self.assertEqual(self.client.get("/api/jobs").status_code, 200)

    # -- token --------------------------------------------------------------

    def test_token_is_required_when_configured(self):
        os.environ[webui_app.TOKEN_ENV] = "s3cret-token"
        self.addCleanup(os.environ.pop, webui_app.TOKEN_ENV, None)

        self.assertEqual(self.client.get("/api/jobs").status_code, 401)
        wrong = self.client.get("/api/jobs", headers={"X-WebUI-Token": "nope"})
        self.assertEqual(wrong.status_code, 401)
        ok = self.client.get("/api/jobs", headers={"X-WebUI-Token": "s3cret-token"})
        self.assertEqual(ok.status_code, 200)
        # A health probe and the built assets must never need the token.
        self.assertEqual(self.client.get("/health").status_code, 200)

        # Opening /?token=... once leaves a cookie, so the SPA keeps working.
        page = self.client.get("/", query_string={"token": "s3cret-token"})
        self.assertEqual(page.status_code, 200)
        cookie = page.headers.get("Set-Cookie", "")
        self.assertIn(webui_app.TOKEN_COOKIE, cookie)
        self.assertIn("HttpOnly", cookie)

    def test_no_token_configured_means_no_gate(self):
        self.assertEqual(self.client.get("/api/jobs").status_code, 200)

    # -- outbound endpoints (SSRF) -----------------------------------------

    def _config_client(self):
        cfg = copy.deepcopy(BASE_CFG)
        saved = []

        def save(new_cfg):
            cfg.clear()
            cfg.update(copy.deepcopy(new_cfg))
            saved.append(new_cfg)

        for name, kwargs in (
            ("load_config", {"side_effect": lambda *a, **k: copy.deepcopy(cfg)}),
            ("save_config_dict", {"side_effect": save}),
        ):
            patcher = mock.patch.object(webui_app, name, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        return saved

    def test_provider_metadata_address_is_refused(self):
        saved = self._config_client()
        r = self.client.post("/api/config/keys/providers",
                             json={"name": "evil", "base_url": "http://169.254.169.254/latest"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("refused", r.get_json()["error"])
        self.assertEqual(saved, [])

    def test_provider_new_private_host_is_refused(self):
        saved = self._config_client()
        r = self.client.post("/api/config/keys/providers",
                             json={"name": "evil", "base_url": "http://10.1.2.3:11434"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("private", r.get_json()["error"])
        self.assertEqual(saved, [])

    def test_provider_already_in_config_may_keep_its_local_url(self):
        saved = self._config_client()
        r = self.client.put("/api/config/keys", json={"providers": [
            {"name": "webai", "base_url": "http://127.0.0.1:8080"},
        ]})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(len(saved), 1)

    def test_discord_webhook_cannot_be_pointed_at_metadata(self):
        self._config_client()
        r = self.client.put("/api/config", json={
            "text": "openai:\n  api_key: sk-old\ndiscord:\n  webhook_url: http://169.254.169.254/latest/meta-data\n",
        })
        self.assertEqual(r.status_code, 400)
        self.assertIn("refused", r.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
