"""Accounts and sessions: hashing, expiry, and the file that holds them."""

import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from pytb import paths, users


class UsersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.path = os.path.join(self.tmp, "users.json")
        patcher = mock.patch.object(paths, "USERS_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _raw(self):
        with open(self.path, encoding="utf-8") as handle:
            return json.load(handle)

    def test_hashing_is_salted_and_verifies(self):
        first = users.hash_password("mật khẩu 1")
        second = users.hash_password("mật khẩu 1")
        self.assertNotEqual(first["salt"], second["salt"], "two hashes share a salt")
        self.assertNotEqual(first["hash"], second["hash"])
        self.assertTrue(users.verify_password(first, "mật khẩu 1"))
        self.assertFalse(users.verify_password(first, "mật khẩu 2"))

    def test_the_file_never_holds_a_password_or_a_session_id(self):
        user = users.create_user("chủ", "bí mật 123", users.OWNER)
        token = users.create_session(user["id"], "ua")
        raw = self._raw()
        blob = json.dumps(raw, ensure_ascii=False)
        self.assertNotIn("bí mật 123", blob)
        self.assertNotIn(token, blob, "the session token is stored in the clear")
        self.assertIn("scrypt", blob)

    def test_login_finds_the_user_by_name_case_insensitively(self):
        users.create_user("Chu", "bí mật 123")
        self.assertIsNotNone(users.authenticate("chu", "bí mật 123"))
        self.assertIsNone(users.authenticate("chu", "sai"))
        self.assertIsNone(users.authenticate("không có", "bí mật 123"))

    def test_a_session_expires(self):
        user = users.create_user("chủ", "bí mật 123")
        token = users.create_session(user["id"])
        self.assertIsNotNone(users.session_user(token))
        with mock.patch.dict(os.environ, {"PYTB_SESSION_DAYS": "1"}):
            pass
        raw = self._raw()
        key = list(raw["sessions"])[0]
        raw["sessions"][key]["expires"] = int(time.time()) - 1
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(raw, handle)
        self.assertIsNone(users.session_user(token), "an expired session still worked")
        self.assertEqual(self._raw()["sessions"], {}, "the expired session is still stored")

    def test_logout_and_delete_end_the_session(self):
        user = users.create_user("chủ", "bí mật 123")
        first = users.create_session(user["id"])
        self.assertTrue(users.destroy_session(first))
        self.assertIsNone(users.session_user(first))

        second = users.create_session(user["id"])
        users.delete_user(user["id"])
        self.assertIsNone(users.session_user(second), "a deleted user kept a working cookie")

    def test_changing_the_password_logs_every_device_out(self):
        user = users.create_user("chủ", "bí mật 123")
        phone = users.create_session(user["id"])
        laptop = users.create_session(user["id"])
        users.set_password(user["id"], "mật khẩu mới")
        self.assertIsNone(users.session_user(phone))
        self.assertIsNone(users.session_user(laptop))
        self.assertIsNotNone(users.authenticate("chủ", "mật khẩu mới"))

    def test_short_password_and_duplicate_name_are_refused(self):
        with self.assertRaises(ValueError):
            users.create_user("chủ", "123")
        users.create_user("chủ", "bí mật 123")
        with self.assertRaises(ValueError):
            users.create_user("chủ", "bí mật 456")

    def test_configured_is_false_until_an_account_exists(self):
        self.assertFalse(users.configured())
        users.create_user("chủ", "bí mật 123")
        self.assertTrue(users.configured())


if __name__ == "__main__":
    unittest.main()
