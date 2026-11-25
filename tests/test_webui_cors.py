"""The Android app is served from its own origin, so the API answers it."""

from tests.web_support import WebUITestCase

APP = "https://localhost"


class TestAppOriginCors(WebUITestCase):
    def test_preflight_is_answered_without_a_session(self):
        r = self.client.open("/api/jobs", method="OPTIONS",
                             headers={"Origin": APP,
                                      "Access-Control-Request-Method": "GET"})
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r.headers.get("Access-Control-Allow-Origin"), APP)
        self.assertIn("GET", r.headers.get("Access-Control-Allow-Methods", ""))

    def test_a_normal_request_carries_the_header(self):
        r = self.client.get("/api/jobs", headers={"Origin": APP})
        self.assertEqual(r.headers.get("Access-Control-Allow-Origin"), APP)
        self.assertIn("Origin", r.headers.get("Vary", ""))

    def test_the_ios_scheme_is_answered_too(self):
        r = self.client.get("/api/jobs", headers={"Origin": "capacitor://localhost"})
        self.assertEqual(r.headers.get("Access-Control-Allow-Origin"),
                         "capacitor://localhost")

    def test_any_other_origin_gets_nothing(self):
        r = self.client.get("/api/jobs", headers={"Origin": "https://evil.example"})
        self.assertIsNone(r.headers.get("Access-Control-Allow-Origin"))

    def test_the_browser_build_is_untouched(self):
        r = self.client.get("/api/jobs")
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.headers.get("Access-Control-Allow-Origin"))
