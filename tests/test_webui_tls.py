"""HTTPS is what lets a phone install the offline PWA — and it is opt-in."""

import os
import tempfile
import unittest
from unittest import mock

from webui import app as webui_app


class TestTlsOptions(unittest.TestCase):
    def test_plain_http_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in ("WEBUI_TLS", "WEBUI_CERT", "WEBUI_KEY"):
                os.environ.pop(key, None)
            self.assertIsNone(webui_app.tls_options())

    def test_a_missing_flag_value_is_still_off(self):
        with mock.patch.dict(os.environ, {"WEBUI_TLS": "0"}):
            self.assertIsNone(webui_app.tls_options())

    def test_the_certificate_paths_come_from_the_environment(self):
        tmp = tempfile.mkdtemp(prefix="tls_")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        cert = os.path.join(tmp, "c.pem")
        key = os.path.join(tmp, "k.pem")
        for path in (cert, key):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x")
        with mock.patch.dict(os.environ, {"WEBUI_TLS": "1", "WEBUI_CERT": cert,
                                          "WEBUI_KEY": key}):
            self.assertEqual(webui_app.tls_options(), (cert, key))

    def test_a_missing_certificate_names_the_file_and_the_tool(self):
        tmp = tempfile.mkdtemp(prefix="tls_")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        cert = os.path.join(tmp, "absent.pem")
        with mock.patch.dict(os.environ, {"WEBUI_TLS": "1", "WEBUI_CERT": cert,
                                          "WEBUI_KEY": cert}):
            with self.assertRaises(SystemExit) as ctx:
                webui_app.tls_options()
        message = str(ctx.exception)
        self.assertIn(cert, message)
        self.assertIn("make_lan_cert.py", message)


if __name__ == "__main__":
    unittest.main()
