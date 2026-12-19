"""Tests for the token-gated Home Assistant event webhook endpoint."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

APP_DIR = Path(__file__).resolve().parents[1] / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(str(_FALLBACK))

import server  # noqa: E402
from settings_manager import SettingsManager  # noqa: E402


class FakeOCClient:
    def __init__(self) -> None:
        self.cwd = "/homeassistant"
        self.connected = True
        self.agent_info = {"name": "opencode"}
        self.active_session_id = "s-active"
        self.notifier = None
        self.prompts: list[dict] = []
        self.fail = False

    def subscribe(self, _cb, **_kw):
        return lambda: None

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def send_prompt(self, text, *, session_id=None, user_id=None, is_admin=True) -> dict:
        self.prompts.append(
            {"text": text, "session_id": session_id, "user_id": user_id, "is_admin": is_admin}
        )
        if self.fail:
            raise RuntimeError("boom secret internals")
        return {"sessionId": session_id or "s-active"}


class FakePoster:
    async def __call__(self, path: str, payload: dict | None):
        return 200, {"result": "ok"}


class HAEventEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def _make_env(self, options: dict) -> tuple[TestClient, FakeOCClient]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        options_path = Path(tmp.name) / "options.json"
        options_path.write_text(json.dumps(options), encoding="utf-8")
        fake_acp = FakeOCClient()
        mgr = SettingsManager(
            options_path=options_path,
            config_path=Path(tmp.name) / "opencode.json",
            model_restrictions_path=Path(tmp.name) / "model_restrictions.json",
            supervisor_token="tok-sup",
            http_post=FakePoster(),
        )
        app = server.create_app(acp=fake_acp, ttyd_url="", settings=mgr)
        app["ha_core_ws_url"] = "ws://127.0.0.1:9/unreachable"
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client, fake_acp

    async def test_feature_off_when_event_token_empty_returns_404(self) -> None:
        client, acp = await self._make_env({"event_token": ""})
        resp = await client.post(
            "/api/ha-event",
            headers={"X-Event-Token": "anything"},
            json={"prompt": "hello"},
        )
        self.assertEqual(resp.status, 404)
        self.assertEqual(acp.prompts, [])

    async def test_missing_or_wrong_token_returns_401(self) -> None:
        client, acp = await self._make_env({"event_token": "tok-correct"})
        for headers in ({}, {"X-Event-Token": "wrong"}, {"X-Event-Token": "tok-correct-but-longer"}, {"X-Event-Token": "tok"}):
            resp = await client.post(
                "/api/ha-event",
                headers=headers,
                json={"prompt": "hello"},
            )
            self.assertEqual(resp.status, 401, headers)
            self.assertEqual(await resp.json(), {"error": "unauthorized"})
        self.assertEqual(acp.prompts, [])

    async def test_valid_token_forwards_prompt_and_returns_202(self) -> None:
        client, acp = await self._make_env({"event_token": "tok-correct"})
        resp = await client.post(
            "/api/ha-event",
            headers={"X-Event-Token": "tok-correct"},
            json={"prompt": "The garage door is open"},
        )
        self.assertEqual(resp.status, 202)
        body = await resp.json()
        self.assertEqual(body, {"ok": True, "sessionId": "s-active"})
        self.assertEqual(len(acp.prompts), 1)
        self.assertEqual(acp.prompts[0]["text"], "The garage door is open")
        self.assertIsNone(acp.prompts[0]["session_id"])
        self.assertIsNone(acp.prompts[0]["user_id"])
        self.assertTrue(acp.prompts[0]["is_admin"])

    async def test_valid_token_with_session_id_forwards_session(self) -> None:
        client, acp = await self._make_env({"event_token": "tok-correct"})
        resp = await client.post(
            "/api/ha-event",
            headers={"X-Event-Token": "tok-correct"},
            json={"prompt": "hello", "session_id": "s-custom"},
        )
        self.assertEqual(resp.status, 202)
        self.assertEqual(await resp.json(), {"ok": True, "sessionId": "s-custom"})
        self.assertEqual(acp.prompts[0]["session_id"], "s-custom")

    async def test_missing_or_empty_prompt_returns_400(self) -> None:
        client, acp = await self._make_env({"event_token": "tok-correct"})
        for payload in ({}, {"prompt": ""}, {"prompt": "   "}, {"prompt": 123}):
            resp = await client.post(
                "/api/ha-event",
                headers={"X-Event-Token": "tok-correct"},
                json=payload,
            )
            self.assertEqual(resp.status, 400, payload)
        self.assertEqual(acp.prompts, [])

    async def test_upstream_failure_returns_generic_502(self) -> None:
        client, acp = await self._make_env({"event_token": "tok-correct"})
        acp.fail = True
        resp = await client.post(
            "/api/ha-event",
            headers={"X-Event-Token": "tok-correct"},
            json={"prompt": "hello"},
        )
        self.assertEqual(resp.status, 502)
        text = await resp.text()
        self.assertNotIn("boom", text)
        self.assertNotIn("secret internals", text)


if __name__ == "__main__":
    unittest.main()
