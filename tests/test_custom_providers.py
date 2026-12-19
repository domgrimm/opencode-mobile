"""Tests for admin-only custom OpenAI-compatible providers."""

from __future__ import annotations

import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(str(_FALLBACK))

import oc_config  # noqa: E402
import server  # noqa: E402
from app_integrations import AppIntegrationManager  # noqa: E402
from settings_manager import (  # noqa: E402
    OPENAI_COMPAT_PACKAGE,
    SettingsError,
    SettingsManager,
)

PROVIDER_KEY = "sk-provider-secret"


class FakePoster:
    async def __call__(self, _path, _payload):
        return 200, {"result": "ok"}


class FakeOCApi:
    async def __call__(self, method: str, path: str, body):
        if path == "/api/info":
            return 200, {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}}
        if path == "/api/model":
            return 200, {"data": []}
        if path in ("/api/mcp", "/api/plugin", "/api/skill", "/api/command", "/api/session?limit=500", "/api/session/active"):
            return 200, {"data": []}
        if path.startswith("/api/experimental/"):
            return 200, {"data": {}}
        return 200, {}


class CustomProviderUnitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "opencode.json"
        self.options_path = self.root / "options.json"
        self.options_path.write_text("{}", encoding="utf-8")

    def _mgr(self, **kwargs) -> SettingsManager:
        kwargs.setdefault("options_path", self.options_path)
        kwargs.setdefault("config_path", self.config_path)
        kwargs.setdefault("model_restrictions_path", self.root / "model_restrictions.json")
        kwargs.setdefault("supervisor_token", "tok")
        kwargs.setdefault("http_post", FakePoster())
        kwargs.setdefault("oc_api", FakeOCApi())

        async def fake_get(path: str):
            if path == "/addons":
                return 200, {"data": {"addons": []}}
            if path == "/core/api/services":
                return 200, []
            return 404, {"message": "not found"}

        kwargs.setdefault("http_get", fake_get)
        kwargs.setdefault(
            "app_mgr",
            AppIntegrationManager(
                config_dir=self.root,
                config_path=self.config_path,
                supervisor_token="tok",
                http_get=fake_get,
            ),
        )
        return SettingsManager(**kwargs)

    def _entry(self, **overrides):
        entry = {
            "name": "Local Ollama",
            "baseURL": "http://host:11434/v1/",
            "apiKey": PROVIDER_KEY,
            "models": {"llama3": "Llama 3"},
        }
        entry.update(overrides)
        return entry

    def test_validation_rejects_bad_input(self) -> None:
        mgr = self._mgr()
        bad_patches = [
            [],
            {"Bad_ID": self._entry()},
            {"": self._entry()},
            {"a" * 65: self._entry()},
            {"ollama": "not an object"},
            {"ollama": self._entry(name="")},
            {"ollama": self._entry(name="   ")},
            {"ollama": self._entry(baseURL="")},
            {"ollama": self._entry(baseURL="not-a-url")},
            {"ollama": self._entry(baseURL="ftp://host/v1")},
            {"ollama": self._entry(models={})},
            {"ollama": self._entry(models="llama3")},
            {"ollama": self._entry(models={"": "No ID"})},
            {"ollama": self._entry(models={"llama3": ""})},
        ]
        for patch in bad_patches:
            with self.assertRaises(SettingsError, msg=repr(patch)):
                mgr.update_custom_providers(patch)

    def test_write_shape_and_api_key_preservation(self) -> None:
        mgr = self._mgr()
        view = mgr.update_custom_providers({"ollama": self._entry()})
        self.assertEqual(
            view,
            [
                {
                    "id": "ollama",
                    "name": "Local Ollama",
                    "baseURL": "http://host:11434/v1",
                    "apiKeySet": True,
                    "models": [{"id": "llama3", "name": "Llama 3"}],
                }
            ],
        )
        self.assertNotIn(PROVIDER_KEY, json.dumps(view))
        self.assertEqual(stat.S_IMODE(self.config_path.stat().st_mode), 0o600)
        cfg = oc_config.load_config(self.config_path)
        self.assertEqual(
            cfg["providers"]["ollama"],
            {
                "name": "Local Ollama",
                "package": OPENAI_COMPAT_PACKAGE,
                "settings": {"baseURL": "http://host:11434/v1", "apiKey": PROVIDER_KEY},
                "models": {"llama3": {"name": "Llama 3"}},
            },
        )

        # Editing without retyping the key keeps the stored key.
        no_key = self._entry(name="Home Ollama", baseURL="http://home:11434/v1")
        no_key.pop("apiKey")
        view = mgr.update_custom_providers({"ollama": no_key})
        self.assertTrue(view[0]["apiKeySet"])
        cfg = oc_config.load_config(self.config_path)
        self.assertEqual(cfg["providers"]["ollama"]["settings"]["apiKey"], PROVIDER_KEY)
        self.assertEqual(cfg["providers"]["ollama"]["settings"]["baseURL"], "http://home:11434/v1")
        self.assertEqual(cfg["providers"]["ollama"]["name"], "Home Ollama")

        # Empty apiKey also keeps the stored key; a non-empty one replaces it.
        mgr.update_custom_providers({"ollama": self._entry(apiKey="")})
        cfg = oc_config.load_config(self.config_path)
        self.assertEqual(cfg["providers"]["ollama"]["settings"]["apiKey"], PROVIDER_KEY)
        mgr.update_custom_providers({"ollama": self._entry(apiKey="sk-new-key")})
        cfg = oc_config.load_config(self.config_path)
        self.assertEqual(cfg["providers"]["ollama"]["settings"]["apiKey"], "sk-new-key")

        # A provider without a key stores no apiKey setting; other entries keep theirs.
        ollama_no_key = self._entry()
        ollama_no_key.pop("apiKey")
        lm_entry = {"name": "LM Studio", "baseURL": "http://host:1234/v1", "models": {"m": "Model M"}}
        view = mgr.update_custom_providers({"lm": lm_entry, "ollama": ollama_no_key})
        self.assertEqual({p["id"]: p["apiKeySet"] for p in view}, {"lm": False, "ollama": True})
        cfg = oc_config.load_config(self.config_path)
        self.assertNotIn("apiKey", cfg["providers"]["lm"]["settings"])
        self.assertEqual(cfg["providers"]["ollama"]["settings"]["apiKey"], "sk-new-key")

        # Full replacement removes omitted providers; empty map clears all.
        view = mgr.update_custom_providers({"lm": {"name": "LM Studio", "baseURL": "http://host:1234/v1", "models": {"m": "Model M"}}})
        self.assertEqual([p["id"] for p in view], ["lm"])
        cfg = oc_config.load_config(self.config_path)
        self.assertEqual(list(cfg["providers"].keys()), ["lm"])
        self.assertEqual(mgr.update_custom_providers({}), [])
        self.assertNotIn("providers", oc_config.load_config(self.config_path))

    def test_update_preserves_non_managed_provider_entries(self) -> None:
        oc_config.save_config(
            {"providers": {"openai": {"package": "@opencode/ai/providers/openai", "settings": {"baseURL": "https://proxy.example/v1"}}}},
            self.config_path,
        )
        mgr = self._mgr()
        mgr.update_custom_providers({"ollama": self._entry()})
        cfg = oc_config.load_config(self.config_path)
        self.assertIn("openai", cfg["providers"])
        self.assertEqual(cfg["providers"]["openai"]["settings"]["baseURL"], "https://proxy.example/v1")
        self.assertIn("ollama", cfg["providers"])

    async def test_snapshot_includes_custom_providers_without_raw_key(self) -> None:
        mgr = self._mgr()
        mgr.update_custom_providers({"ollama": self._entry()})
        snap = await mgr.snapshot()
        self.assertEqual(snap["errors"], {})
        self.assertEqual(snap["custom_providers"][0]["id"], "ollama")
        self.assertTrue(snap["custom_providers"][0]["apiKeySet"])
        self.assertNotIn("apiKey", snap["custom_providers"][0])
        self.assertNotIn(PROVIDER_KEY, json.dumps(snap))

    async def test_settings_update_scope_and_non_admin_strip(self) -> None:
        mgr = self._mgr()
        sent: list[dict] = []

        async def send(page: dict) -> None:
            sent.append(page)

        await server._handle_settings_command(
            mgr,
            send,
            "settings_update",
            {"scope": "custom_providers", "patch": {"ollama": self._entry()}, "requestId": "r1"},
            is_admin=True,
        )
        self.assertEqual(sent[0]["type"], "settings_result")
        self.assertTrue(sent[0]["ok"], sent[0])
        self.assertEqual(sent[0]["message"], "Saved custom providers. New models appear in the picker immediately.")
        self.assertEqual(sent[0]["action"], "custom_providers")
        self.assertEqual(sent[1]["type"], "settings_state")
        self.assertIn("custom_providers", sent[1]["settings"])
        self.assertNotIn(PROVIDER_KEY, json.dumps(sent))

        sent.clear()
        await server._handle_settings_command(mgr, send, "settings_get", {}, is_admin=False)
        self.assertEqual(sent[-1]["type"], "settings_state")
        self.assertNotIn("custom_providers", sent[-1]["settings"])
        self.assertNotIn(PROVIDER_KEY, json.dumps(sent))

    async def test_settings_state_lists_providers_and_connection_state(self) -> None:
        mgr = self._mgr()
        sent: list[dict] = []

        async def send(page: dict) -> None:
            sent.append(page)

        class Login:
            async def refresh_providers(self):
                return [{"id": "anthropic", "name": "Anthropic", "connected": True, "methods": []}]

        await server._handle_settings_command(mgr, send, "settings_get", {}, is_admin=False, login_mgr=Login())
        providers = sent[-1]["settings"]["providers"]
        self.assertEqual(providers[0]["id"], "anthropic")
        self.assertTrue(providers[0]["connected"])


if __name__ == "__main__":
    unittest.main()
