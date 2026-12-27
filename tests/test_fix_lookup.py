"""The lookup fallback chain: own models, and dropped connections fall through."""

import http.client
import unittest
from unittest import mock

from webui import lookup

_CONFIG = {
    "lookup": {"engine": "groq", "model": "groq-only"},
    "groq": {"type": "openai_compatible", "base_url": "https://a.example/v1",
             "api_key": "k", "model": "groq-default"},
    "deepseek": {"type": "openai_compatible", "base_url": "https://b.example",
                 "api_key": "k", "model": "deepseek-default"},
}


class TestLookupFallback(unittest.TestCase):
    def test_the_lookup_model_is_only_for_the_preferred_engine(self):
        models = {row["engine"]: row["model"] for row in lookup._resolve_all(_CONFIG)}
        self.assertEqual(models, {"groq": "groq-only", "deepseek": "deepseek-default"})

    def test_without_an_engine_the_first_provider_gets_the_model(self):
        config = {**_CONFIG, "lookup": {"model": "mine"}}
        self.assertEqual([row["model"] for row in lookup._resolve_all(config)],
                         ["mine", "deepseek-default"])

    def test_a_dropped_answer_is_a_lookup_error(self):
        reply = mock.MagicMock()
        reply.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b"")
        with mock.patch("webui.lookup.urllib.request.urlopen", return_value=reply):
            with self.assertRaises(lookup.LookupError):
                lookup._call(lookup._resolve_all(_CONFIG)[0], "x", "")


if __name__ == "__main__":
    unittest.main()
