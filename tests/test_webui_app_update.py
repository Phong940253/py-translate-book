"""Publishing and serving APKs: what the in-app updater asks for.

The phone can only update itself if the server can answer two questions honestly:
"which build is the newest?" and "give me its bytes, from where I stopped". Both
answers must survive the boring cases, which is what these tests pin:

* a server that has never released anything says 404, not "version 0";
* several APKs in the folder resolve to the *numerically* newest one ("1.10"
  beats "1.9" — sorting the names as strings gets this wrong);
* release notes belong to one version, so an old APK lying around does not wear
  the new notes;
* a hand-copied APK still publishes itself, without a version code — the client
  then compares version names instead of codes;
* the download route honours ``Range`` (a dropped Wi-Fi download resumes) and
  refuses anything that is not a release APK name.
"""

import hashlib
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pytb import paths

from tests.web_support import WebUITestCase

PAYLOAD = b"PK\x03\x04" + os.urandom(2048)


class AppUpdateBase(WebUITestCase):
    def setUp(self):
        super().setUp()
        self.app_dir = os.path.join(self.tmp, "app")
        os.makedirs(self.app_dir, exist_ok=True)
        patcher = mock.patch.object(paths, "APP_DIR", self.app_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def put_apk(self, version: str, payload: bytes = PAYLOAD) -> str:
        name = "py-translate-book-%s.apk" % version
        with open(os.path.join(self.app_dir, name), "wb") as handle:
            handle.write(payload)
        return name

    def put_manifest(self, **fields) -> None:
        with open(os.path.join(self.app_dir, "release.json"), "w", encoding="utf-8") as handle:
            json.dump(fields, handle)

    def version(self):
        return self.client.get("/api/app/version")


class TestVersionRoute(AppUpdateBase):
    def test_an_empty_folder_says_there_is_no_release(self):
        response = self.version()
        self.assertEqual(response.status_code, 404)
        self.assertIn("no release", response.get_json()["error"])

    def test_the_payload_carries_everything_the_phone_needs(self):
        name = self.put_apk("1.6")
        self.put_manifest(versionName="1.6", versionCode=7, notes="- Một việc\n- Việc khác",
                          releasedAt="2026-06-12T10:00:00")

        body = self.version().get_json()

        self.assertEqual(body["versionName"], "1.6")
        self.assertEqual(body["versionCode"], 7)
        self.assertEqual(body["size"], len(PAYLOAD))
        self.assertEqual(body["sha256"], hashlib.sha256(PAYLOAD).hexdigest())
        self.assertEqual(body["apk"], "/api/app/apk/" + name)
        self.assertIn("Một việc", body["notes"])
        self.assertEqual(body["releasedAt"], "2026-06-12T10:00:00")

    def test_the_newest_version_wins_numerically_not_alphabetically(self):
        self.put_apk("1.9")
        newest = self.put_apk("1.10")

        body = self.version().get_json()

        self.assertEqual(body["apk"], "/api/app/apk/" + newest)

    def test_an_older_apk_does_not_wear_the_new_notes(self):
        self.put_apk("1.5")
        self.put_apk("1.6")
        self.put_manifest(versionName="1.6", versionCode=7, notes="- chỉ dành cho 1.6")

        with mock.patch("os.listdir", return_value=["py-translate-book-1.5.apk"]):
            body = self.version().get_json()

        self.assertEqual(body["versionName"], "1.5")
        self.assertEqual(body["notes"], "")
        self.assertIsNone(body["versionCode"])

    def test_a_hand_copied_apk_publishes_itself_without_a_version_code(self):
        self.put_apk("2.0")

        body = self.version().get_json()

        self.assertEqual(body["versionName"], "2.0")
        self.assertIsNone(body["versionCode"])
        self.assertEqual(body["notes"], "")

    def test_a_broken_release_json_never_breaks_the_answer(self):
        self.put_apk("1.6")
        with open(os.path.join(self.app_dir, "release.json"), "w", encoding="utf-8") as handle:
            handle.write("{not json")

        body = self.version().get_json()

        self.assertEqual(body["versionName"], "1.6")
        self.assertIsNone(body["versionCode"])

    def test_the_answer_is_not_cached_by_the_browser(self):
        self.put_apk("1.6")
        self.assertEqual(self.version().headers["Cache-Control"], "no-store")


class TestApkRoute(AppUpdateBase):
    def test_the_whole_file_comes_back_with_the_installer_mime_type(self):
        name = self.put_apk("1.6")

        response = self.client.get("/api/app/apk/" + name)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, PAYLOAD)
        self.assertEqual(response.headers["Content-Type"],
                         "application/vnd.android.package-archive")
        self.assertEqual(response.headers["Accept-Ranges"], "bytes")

    def test_a_range_request_resumes_mid_file(self):
        name = self.put_apk("1.6")

        response = self.client.get("/api/app/apk/" + name, headers={"Range": "bytes=100-199"})

        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.data, PAYLOAD[100:200])
        self.assertEqual(response.headers["Content-Range"],
                         "bytes 100-199/%d" % len(PAYLOAD))

    def test_an_unsatisfiable_range_is_416(self):
        name = self.put_apk("1.6")

        response = self.client.get("/api/app/apk/" + name,
                                   headers={"Range": "bytes=%d-" % (len(PAYLOAD) + 10)})

        self.assertEqual(response.status_code, 416)
        self.assertEqual(response.headers["Content-Range"], "bytes */%d" % len(PAYLOAD))

    def test_only_release_apk_names_are_served(self):
        self.put_apk("1.6")
        self.put_manifest(versionName="1.6", versionCode=7)

        for name in ("release.json", "..%2F..%2Fconfig.yaml", "py-translate-book-1.6.apk2",
                     "py-translate-book-1.6.apk.part"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get("/api/app/apk/" + name).status_code, 404)

    def test_a_missing_file_is_404_not_a_crash(self):
        response = self.client.get("/api/app/apk/py-translate-book-9.9.apk")
        self.assertEqual(response.status_code, 404)

    def test_head_reports_the_size_without_the_body(self):
        name = self.put_apk("1.6")

        response = self.client.head("/api/app/apk/" + name)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Length"], str(len(PAYLOAD)))
        self.assertEqual(response.data, b"")


if __name__ == "__main__":
    unittest.main()
