"""Who may do what: LAN is the owner, the internet reads, X-Forwarded-For lies."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from tests import app_env  # noqa: F401  (before webui.app)
from pytb import paths, users
from webui import rate_limit
from webui.app import create_app

LAN = "192.168.1.20"
LOCAL = "127.0.0.1"
PUBLIC = "203.0.113.9"


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.object(paths, "USERS_PATH", os.path.join(self.tmp, "users.json"))
        patcher.start()
        self.addCleanup(patcher.stop)
        rate_limit.reset()
        self.addCleanup(rate_limit.reset)
        # Remote access is opt-in (the config holds API keys); these tests are
        # about what a remote visitor may do *once the owner has opened it*.
        env = mock.patch.dict(os.environ, {"PYTB_ALLOW_REMOTE": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app()
        self.client = self.app.test_client()

    def request(self, method, path, addr=LOCAL, **kwargs):
        return self.client.open(path, method=method, environ_base={"REMOTE_ADDR": addr}, **kwargs)

    def login(self, name, password, addr=PUBLIC):
        return self.request("POST", "/api/auth/login", addr=addr, json={"name": name, "password": password})

    def test_the_lan_is_the_owner_without_any_login(self):
        for addr in (LOCAL, LAN, "10.0.0.5", "::1"):
            me = self.request("GET", "/api/auth/me", addr=addr).json
            self.assertEqual(me["role"], "owner", f"{addr} is not the owner")
            self.assertTrue(me["lan"])
            self.assertIsNone(me["user"])

    def test_a_stranger_reads_but_cannot_change_anything(self):
        users.create_user("chủ", "bí mật 123", users.OWNER)
        doc = self.request("GET", "/api/library/items?limit=1", addr=PUBLIC)
        self.assertEqual(doc.status_code, 200, "a reader cannot even open the library")
        self.assertEqual(self.request("GET", "/api/auth/me", addr=PUBLIC).json["role"], "reader")

        blocked = self.request("POST", "/api/jobs", addr=PUBLIC, json={})
        self.assertEqual(blocked.status_code, 401)
        self.assertTrue(blocked.json.get("login_required"), "the SPA cannot tell it should open /login")

    def test_a_reader_keeps_its_place_its_notes_and_its_statistics(self):
        users.create_user("chủ", "bí mật 123", users.OWNER)
        for path in ("/api/reader/state", "/api/reader/annotations", "/api/reading/sync"):
            response = self.request("PUT" if path.endswith("state") else "POST", path, addr=PUBLIC, json={})
            # Not "forbidden": the browser may ask them to sign in, and until then
            # it keeps their place itself. The files on disk are the owner's.
            self.assertEqual(response.status_code, 401, path)
            self.assertTrue(response.json["login_required"], path)

    def test_having_accounts_does_not_open_the_port(self):
        """Remote access is a decision, not a side effect of creating a user.

        config.yaml holds provider API keys and scanners knock on this port, so
        the old "outside clients never get an answer" stays the default even
        once accounts exist. PYTB_ALLOW_REMOTE=1 (or WEBUI_PUBLIC=1) is how the
        owner says "let people sign in from outside"."""
        users.create_user("chủ", "bí mật 123", users.OWNER)
        with mock.patch.dict(os.environ, {"PYTB_ALLOW_REMOTE": ""}):
            for path in ("/health", "/api/library/items", "/api/auth/me"):
                r = self.request("GET", path, addr=PUBLIC)
                self.assertEqual(r.status_code, 403, f"{path} answered a stranger")

        with mock.patch.dict(os.environ, {"WEBUI_PUBLIC": "1"}):
            self.assertEqual(self.request("GET", "/health", addr=PUBLIC).status_code, 200)

    def test_login_grants_the_account_role_and_logout_ends_it(self):
        users.create_user("chủ", "bí mật 123", users.OWNER)
        response = self.login("chủ", "bí mật 123")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["role"], "owner")
        cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)

        me = self.request("GET", "/api/auth/me", addr=PUBLIC).json
        self.assertEqual(me["role"], "owner")
        self.assertEqual(me["user"]["name"], "chủ")

        self.request("POST", "/api/auth/logout", addr=PUBLIC)
        self.assertEqual(self.request("GET", "/api/auth/me", addr=PUBLIC).json["role"], "reader")

    def test_a_wrong_password_says_nothing_about_the_account(self):
        users.create_user("chủ", "bí mật 123")
        self.assertEqual(self.login("chủ", "sai").json["error"], self.login("không có", "sai").json["error"])

    def test_six_attempts_are_too_many(self):
        users.create_user("chủ", "bí mật 123")
        codes = [self.login("chủ", "sai").status_code for _ in range(6)]
        self.assertEqual(codes[:5], [401] * 5)
        self.assertEqual(codes[5], 429)
        self.assertGreater(int(self.login("chủ", "sai").headers.get("Retry-After", "0")), 0)

    def test_a_forwarded_header_cannot_promote_to_owner(self):
        users.create_user("chủ", "bí mật 123", users.OWNER)
        spoofed = self.client.open(
            "/api/auth/me",
            method="GET",
            environ_base={"REMOTE_ADDR": PUBLIC},
            headers={"X-Forwarded-For": LAN},
        )
        self.assertEqual(spoofed.json["role"], "reader", "X-Forwarded-For was trusted")

        with mock.patch.dict(os.environ, {"PYTB_TRUST_PROXY": "1"}):
            trusted = self.client.open(
                "/api/auth/me",
                method="GET",
                environ_base={"REMOTE_ADDR": PUBLIC},
                headers={"X-Forwarded-For": LAN},
            )
        self.assertEqual(trusted.json["role"], "owner", "PYTB_TRUST_PROXY was ignored")

    def test_the_owner_manages_accounts_and_a_reader_cannot(self):
        users.create_user("chủ", "bí mật 123", users.OWNER)
        created = self.request("POST", "/api/admin/users", json={"name": "bạn", "password": "mật khẩu 1"})
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json["user"]["role"], "reader")

        # 401, not 403: outside the LAN with no session the SPA should open the
        # login page rather than show a "not allowed" dead end.
        anonymous = self.request("GET", "/api/admin/users", addr=PUBLIC)
        self.assertEqual(anonymous.status_code, 401)
        self.assertTrue(anonymous.json.get("login_required"))
        self.login("bạn", "mật khẩu 1")
        self.assertEqual(
            self.request("POST", "/api/admin/users", addr=PUBLIC, json={"name": "x", "password": "yyyyyy"}).status_code,
            403,
            "a reader created an account",
        )

    def test_public_paths_stay_open_so_the_login_page_can_render(self):
        users.create_user("chủ", "bí mật 123", users.OWNER)
        for path in ("/health", "/sw.js", "/manifest.webmanifest", "/assets/index.js"):
            self.assertNotEqual(self.request("GET", path, addr=PUBLIC).status_code, 403, path)


if __name__ == "__main__":
    unittest.main()
