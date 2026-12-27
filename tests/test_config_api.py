"""The JSON config API that replaced the server-rendered v1 pages.

Keys, GUI settings and the advanced YAML editor are only reachable through
these endpoints now, so they get their own coverage instead of the deleted
form-POST tests.
"""

from __future__ import annotations

import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import app_env  # noqa: F401  (before webui.app)
from webui import app as webui_app


BASE_CFG = {
    "openai": {"api_key": "sk-old", "model": "gpt-4o-mini", "models": ["gpt-4o-mini"]},
    "gemini": {"api_key": "", "model": "gemini-2.0-flash"},
    "webai": {"base_url": "http://127.0.0.1:8080"},
    "mistral": {"type": "openai_compatible", "base_url": "https://api.mistral.ai/v1", "api_key": "mi-key"},
    "translation": {"segment_translation": {"enabled": True}},
}


class _ConfigFixtures:
    """Shared setUp/helpers; no test methods so subclasses do not re-run them."""

    def setUp(self):
        self.app = webui_app.app
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

        self.cfg = copy.deepcopy(BASE_CFG)
        self.saved = []

        self._patch("load_config", side_effect=lambda *a, **k: copy.deepcopy(self.cfg))
        self._patch("save_config_dict", side_effect=self._save)
        self._patch("save_config_text", side_effect=self._save_text)
        self._patch("fetch_models", return_value={"engine": "openai", "models": [], "source": "config"})

    def _patch(self, name, **kwargs):
        patcher = mock.patch.object(webui_app, name, **kwargs)
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def _save(self, cfg, **kwargs):
        self.cfg = copy.deepcopy(cfg)
        self.saved.append(cfg)

    def _save_text(self, text):
        self.saved.append(text)


class ConfigApiTests(_ConfigFixtures, unittest.TestCase):
    # -- keys -------------------------------------------------------------

    def test_keys_payload_lists_providers_and_masks_keys(self):
        data = self.client.get("/api/config/keys").get_json()
        names = [p["name"] for p in data["providers"]]
        self.assertEqual(names, ["openai", "gemini", "webai", "mistral"])
        openai = data["providers"][0]
        self.assertTrue(openai["has_key"])
        self.assertTrue(openai["ready"])
        self.assertNotIn("sk-old", str(data), "the raw key must never leave the server")
        mistral = data["providers"][-1]
        self.assertTrue(mistral["removable"])
        self.assertFalse(data["providers"][1]["has_key"], "gemini has no key")

    def test_saving_a_key_keeps_the_untouched_fields(self):
        response = self.client.put("/api/config/keys", json={"providers": [
            {"name": "openai", "api_key": "sk-new"},
            {"name": "gemini", "api_key": "********"},
        ]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.cfg["openai"]["api_key"], "sk-new")
        self.assertEqual(self.cfg["openai"]["model"], "gpt-4o-mini", "model preserved")
        self.assertEqual(self.cfg["gemini"]["api_key"], "", "the mask means 'unchanged'")

    def test_saving_models_splits_lines_and_clear_empties_them(self):
        self.client.put("/api/config/keys", json={"providers": [
            {"name": "mistral", "models": "a\n\n b \n"},
        ]})
        self.assertEqual(self.cfg["mistral"]["models"], ["a", "b"])

        self.client.put("/api/config/keys", json={"providers": [
            {"name": "mistral", "clear_models": True},
        ]})
        self.assertEqual(self.cfg["mistral"]["models"], [])

    def test_saving_an_unknown_provider_is_rejected(self):
        response = self.client.put("/api/config/keys", json={"providers": [
            {"name": "not-a-provider", "api_key": "x"},
        ]})
        self.assertEqual(response.status_code, 400)
        self.assertIn("unknown provider", response.get_json()["error"])
        self.assertEqual(self.saved, [], "nothing is written on error")

    def test_adding_and_removing_an_openai_compatible_provider(self):
        added = self.client.post("/api/config/keys/providers", json={
            "name": "groq", "base_url": "https://api.groq.com/openai/v1",
            "api_key": "gsk", "model": "llama-3.1-70b",
        })
        self.assertEqual(added.status_code, 201)
        self.assertEqual(self.cfg["groq"]["type"], "openai_compatible")
        self.assertIn("groq", [p["name"] for p in added.get_json()["providers"]])

        removed = self.client.delete("/api/config/keys/providers/groq")
        self.assertEqual(removed.status_code, 200)
        self.assertNotIn("groq", self.cfg)

    def test_provider_add_validates_name_and_duplicates(self):
        bad = self.client.post("/api/config/keys/providers", json={
            "name": "bad name!", "base_url": "https://x",
        })
        self.assertEqual(bad.status_code, 400)

        reserved = self.client.post("/api/config/keys/providers", json={
            "name": "translation", "base_url": "https://x",
        })
        self.assertEqual(reserved.status_code, 400)

        dup = self.client.post("/api/config/keys/providers", json={
            "name": "mistral", "base_url": "https://x",
        })
        self.assertEqual(dup.status_code, 409)

        no_url = self.client.post("/api/config/keys/providers", json={"name": "fresh"})
        self.assertEqual(no_url.status_code, 400)

    def test_removing_a_builtin_provider_is_refused(self):
        response = self.client.delete("/api/config/keys/providers/openai")
        self.assertEqual(response.status_code, 400)
        self.assertIn("openai", self.cfg)
        self.assertEqual(self.saved, [])

    # -- settings ---------------------------------------------------------

    def test_settings_payload_carries_groups_and_labels(self):
        data = self.client.get("/api/config/settings").get_json()
        self.assertTrue(data["groups"])
        field = data["groups"][0]["fields"][0]
        self.assertIn("path", field)
        self.assertIn("label_text", field)

    def test_settings_save_writes_values(self):
        data = self.client.get("/api/config/settings").get_json()
        # flip the first boolean field we can find; the payload shape is what the
        # GUI posts back.
        target = None
        for group in data["groups"]:
            for field in group["fields"]:
                if field["kind"] == "bool":
                    target = field
                    break
            if target:
                break
        self.assertIsNotNone(target, "a boolean setting must exist")
        values = {target["path"]: not target["value"]}
        response = self.client.put("/api/config/settings", json={"values": values})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertTrue(response.get_json()["ok"])
        self.assertTrue(self.saved)

    def test_settings_invalid_number_reports_the_field(self):
        groups = self.client.get("/api/config/settings").get_json()["groups"]
        target = None
        for group in groups:
            for field in group["fields"]:
                if field["kind"] in ("int", "float") and "min" in (field.get("extra") or {}):
                    target = field
                    break
            if target:
                break
        self.assertIsNotNone(target, "a bounded number setting must exist")
        response = self.client.put("/api/config/settings", json={
            "values": {target["path"]: "not-a-number"},
        })
        self.assertEqual(response.status_code, 400)
        body = response.get_json()
        self.assertEqual(body["error"], "invalid settings")
        self.assertTrue(body["errors"])
        self.assertEqual(self.saved, [])

    # -- advanced YAML ----------------------------------------------------

    def test_advanced_config_masks_keys_and_saves_text(self):
        data = self.client.get("/api/config").get_json()
        self.assertIn("openai", data["text"])
        self.assertNotIn("sk-old", data["text"], "the editor must not leak keys")

        ok = self.client.put("/api/config", json={"text": "openai:\n  model: gpt-4o\n"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.saved, ["openai:\n  model: gpt-4o\n"])

        missing = self.client.put("/api/config", json={})
        self.assertEqual(missing.status_code, 400)

    def test_models_endpoint_rejects_unknown_engine(self):
        self.assertEqual(self.client.get("/api/config/models?engine=openai").status_code, 200)
        self.assertEqual(self.client.get("/api/config/models?engine=nope").status_code, 400)

    def test_test_discord_reports_the_notifier_result(self):
        with mock.patch(
            "pytb.discord_notifier.DiscordNotifier.send_test_message",
            return_value=True,
        ):
            body = self.client.post("/api/config/test-discord").get_json()
        self.assertTrue(body["success"])


if __name__ == "__main__":
    unittest.main()


class ConfigStoreGuardTests(unittest.TestCase):
    """`save_config_dict` must not wipe sections it was not told to remove."""

    def setUp(self):
        import tempfile
        import shutil

        from pytb import config as config_mod

        self.config_mod = config_mod
        self.tmp = tempfile.mkdtemp(prefix="cfg-guard-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "config.yaml")
        self.full = {
            "webai": {"base_url": "http://localhost:6969", "chat_mode": True},
            "openai": {"api_key": "sk-old", "model": "gpt-4o"},
            "translation": {"segment_translation": {"enabled": True}},
        }
        config_mod.save_config_dict(self.full, self.path)

    def test_a_partial_config_cannot_drop_the_engine_section(self):
        # This is exactly how the `webai:` block disappeared on 2026-11-18:
        # a config built from nowhere was saved over the real one, and the next
        # job talked to fallback defaults with no visible error.
        partial = {"openai": {"api_key": "sk-new", "model": "gpt-4o"}}
        with self.assertRaises(ValueError) as caught:
            self.config_mod.save_config_dict(partial, self.path)
        self.assertIn("webai", str(caught.exception))
        self.assertIn("translation", str(caught.exception))

        # The file on disk is untouched, so a refused save cannot cost a config.
        self.assertEqual(self.config_mod.load_config(self.path), self.full)

    def test_removing_a_section_is_allowed_when_named(self):
        cfg = self.config_mod.load_config(self.path)
        cfg.pop("openai")
        self.config_mod.save_config_dict(cfg, self.path, allow_remove=["openai"])
        self.assertNotIn("openai", self.config_mod.load_config(self.path))
        self.assertIn("webai", self.config_mod.load_config(self.path))

    def test_an_unparseable_file_can_still_be_replaced(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("this: [is: not: yaml\n")
        self.config_mod.save_config_dict({"webai": {"base_url": "x"}}, self.path)
        self.assertEqual(self.config_mod.load_config(self.path), {"webai": {"base_url": "x"}})


class ConfigApiSaveGuardTests(_ConfigFixtures, unittest.TestCase):
    """The HTTP layer reports a refused save as 400 and keeps `webai` on success."""

    def test_settings_save_keeps_other_engine_sections(self):
        data = self.client.put("/api/config/settings", json={"values": {}})
        self.assertEqual(data.status_code, 200, data.get_data(as_text=True))
        self.assertIn("webai", self.cfg)
        self.assertEqual(self.cfg["webai"], BASE_CFG["webai"])

    def test_a_refused_save_is_a_400_not_a_500(self):
        def refuse(cfg, **kwargs):
            raise ValueError("refusing to drop config sections: webai")

        with mock.patch.object(webui_app, "save_config_dict", side_effect=refuse):
            response = self.client.put("/api/config/settings", json={"values": {}})
        self.assertEqual(response.status_code, 400)
        self.assertIn("webai", response.get_json()["error"])
