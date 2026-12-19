"""Tests for ProviderLogin on OpenCode's `/api/integration` endpoints."""

from __future__ import annotations

import asyncio
import base64
import sys
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

APP_DIR = Path(__file__).resolve().parents[1] / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(str(_FALLBACK))

from providers import ProviderLogin  # noqa: E402


class FakeOpenCode:
    """Small in-memory OpenCode integrations API."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, object]] = []
        self.auth_headers: list[str] = []
        self.integrations: list[dict] = [
            {
                "id": "anthropic",
                "name": "Anthropic",
                "methods": [{"type": "key", "label": "API key"}],
                "connections": [],
            },
            {
                "id": "openai",
                "name": "OpenAI",
                "methods": [{"type": "oauth", "id": "oauth", "label": "ChatGPT sign in"}],
                "connections": [{"id": "cred-1", "type": "credential", "label": "ChatGPT", "method": "oauth"}],
            },
            {
                "id": "github",
                "name": "GitHub",
                "methods": [{"type": "command", "id": "device", "label": "Device code"}],
                "connections": [],
            },
        ]
        self.oauth_attempts: dict[str, dict] = {}
        self.oauth_status: dict[str, list[dict]] = {}
        self.oauth_complete_error: tuple[int, dict] | None = None
        self.oauth_start_mode = "code"
        self.key_error: tuple[int, dict] | None = None
        self.command_status: dict[str, list[dict]] = {}
        self.command_next = 0
        self.deleted: list[str] = []

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/api/integration", self.handle_list)
        app.router.add_get("/api/integration/{pid}", self.handle_get)
        app.router.add_delete("/api/credential/{cid}", self.handle_credential_delete)
        app.router.add_post("/api/integration/{pid}/connect/key", self.handle_key)
        app.router.add_post("/api/integration/{pid}/connect/oauth", self.handle_oauth_start)
        app.router.add_get("/api/integration/{pid}/connect/oauth/{aid}", self.handle_oauth_status)
        app.router.add_post("/api/integration/{pid}/connect/oauth/{aid}/complete", self.handle_oauth_complete)
        app.router.add_delete("/api/integration/{pid}/connect/oauth/{aid}", self.handle_delete)
        app.router.add_post("/api/integration/{pid}/connect/command", self.handle_command_start)
        app.router.add_get("/api/integration/{pid}/connect/command/{aid}", self.handle_command_status)
        app.router.add_delete("/api/integration/{pid}/connect/command/{aid}", self.handle_delete)
        return app

    def _record(self, request: web.Request, body: object = None) -> None:
        self.requests.append((request.method, request.path, body))
        self.auth_headers.append(request.headers.get("Authorization", ""))

    async def handle_list(self, request: web.Request) -> web.Response:
        self._record(request)
        return web.json_response({"location": {"directory": "/workspace"}, "data": self.integrations})

    async def handle_get(self, request: web.Request) -> web.Response:
        self._record(request)
        pid = request.match_info["pid"]
        item = next((x for x in self.integrations if x["id"] == pid), None)
        if item is None:
            return web.json_response({"message": f"Integration not found: {pid}"}, status=404)
        return web.json_response({"location": {"directory": "/workspace"}, "data": item})

    async def handle_credential_delete(self, request: web.Request) -> web.Response:
        self._record(request)
        cid = request.match_info["cid"]
        self.deleted.append(cid)
        for item in self.integrations:
            item["connections"] = [c for c in item.get("connections", []) if c.get("id") != cid]
        return web.Response(status=204)

    async def handle_key(self, request: web.Request) -> web.Response:
        body = await request.json()
        self._record(request, body)
        if self.key_error:
            return web.json_response(self.key_error[1], status=self.key_error[0])
        return web.Response(status=204)

    async def handle_oauth_start(self, request: web.Request) -> web.Response:
        body = await request.json()
        self._record(request, body)
        aid = f"att-{len(self.oauth_attempts) + 1}"
        self.oauth_attempts[aid] = {"provider": request.match_info["pid"], "body": body}
        self.oauth_status.setdefault(
            aid,
            [{"status": "pending", "time": {"created": 1, "expires": 999}}],
        )
        data = {
            "attemptID": aid,
            "url": "https://auth.example.com/authorize?state=xyz",
            "instructions": "Open the link and paste the redirect URL.",
            "mode": self.oauth_start_mode,
            "time": {"created": 1, "expires": 999},
        }
        if self.oauth_start_mode == "code":
            data["paste"] = True
        return web.json_response({"location": {"directory": "/workspace"}, "data": data})

    async def handle_oauth_status(self, request: web.Request) -> web.Response:
        aid = request.match_info["aid"]
        self._record(request)
        seq = self.oauth_status.get(aid) or [{"status": "expired", "time": {"created": 1, "expires": 2}}]
        item = seq.pop(0) if len(seq) > 1 else seq[0]
        return web.json_response({"location": {"directory": "/workspace"}, "data": item})

    async def handle_oauth_complete(self, request: web.Request) -> web.Response:
        body = await request.json()
        aid = request.match_info["aid"]
        self._record(request, body)
        if self.oauth_complete_error:
            return web.json_response(self.oauth_complete_error[1], status=self.oauth_complete_error[0])
        if aid not in self.oauth_attempts:
            return web.json_response({"message": "IntegrationAttemptNotFoundError"}, status=404)
        self.oauth_status[aid] = [{"status": "complete", "time": {"created": 1, "expires": 999}}]
        return web.Response(status=204)

    async def handle_command_start(self, request: web.Request) -> web.Response:
        body = await request.json()
        self._record(request, body)
        self.command_next += 1
        aid = f"cmd-{self.command_next}"
        self.command_status.setdefault(
            aid,
            [
                {"status": "pending", "message": "Open https://device.example.com/code and enter ABCD", "time": {"created": 1, "expires": 999}}
            ],
        )
        return web.json_response({"location": {"directory": "/workspace"}, "data": {"attemptID": aid, "time": {"created": 1, "expires": 999}}})

    async def handle_command_status(self, request: web.Request) -> web.Response:
        aid = request.match_info["aid"]
        self._record(request)
        seq = self.command_status.get(aid) or [{"status": "failed", "message": "gone", "time": {"created": 1, "expires": 2}}]
        item = seq.pop(0) if len(seq) > 1 else seq[0]
        return web.json_response({"location": {"directory": "/workspace"}, "data": item})

    async def handle_delete(self, request: web.Request) -> web.Response:
        self._record(request)
        self.deleted.append(f"{request.match_info['pid']}:{request.match_info['aid']}")
        return web.Response(status=204)


class ProviderLoginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.fake = FakeOpenCode()
        self.srv = TestServer(self.fake.app())
        await self.srv.start_server()
        self.addAsyncCleanup(self.srv.close)
        self.events: list[dict] = []
        self.successes = 0

        async def broadcast(ev: dict) -> None:
            self.events.append(ev)

        self.broadcast = broadcast

        async def on_success() -> None:
            self.successes += 1

        self.on_success = on_success
        self.mgr = ProviderLogin(
            base_url=str(self.srv.make_url("")).rstrip("/"),
            password="secret",
            poll_interval=0.01,
        )
        self.addAsyncCleanup(self.mgr.cancel)

    def _assert_last_event(self, state: str) -> dict:
        ev = self.events[-1]
        self.assertEqual(ev["type"], "login_update")
        self.assertEqual(ev["state"], state)
        self.assertEqual(ev["login"]["state"], state)
        return ev

    async def _wait_state(self, state: str, timeout: float = 3.0) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            if self.events and self.events[-1].get("state") == state:
                return self.events[-1]
            await asyncio.sleep(0.01)
        self.fail(f"Timed out waiting for login state {state}; last={self.events[-1] if self.events else None}")

    async def test_list_providers_maps_methods_and_connected(self) -> None:
        providers = await self.mgr.list_providers()
        self.assertEqual(
            providers,
            [
                {
                    "id": "anthropic",
                    "name": "Anthropic",
                    "methods": [{"type": "key", "label": "API key"}],
                    "connected": False,
                },
                {
                    "id": "openai",
                    "name": "OpenAI",
                    "methods": [{"type": "oauth", "id": "oauth", "label": "ChatGPT sign in"}],
                    "connected": True,
                },
                {
                    "id": "github",
                    "name": "GitHub",
                    "methods": [{"type": "command", "id": "device", "label": "Device code"}],
                    "connected": False,
                },
            ],
        )
        # Basic auth with the OpenCode server password
        expected = "Basic " + base64.b64encode(b"opencode:secret").decode()
        self.assertEqual(self.fake.auth_headers[0], expected)
        self.assertEqual(self.mgr.snapshot()["providers"], providers)

    async def test_disconnect_provider_removes_credentials(self) -> None:
        providers = await self.mgr.disconnect_provider("openai")
        self.assertEqual(self.fake.deleted, ["cred-1"])
        self.assertFalse(next(p for p in providers if p["id"] == "openai")["connected"])
        self.assertTrue(any(r[0] == "DELETE" and r[1] == "/api/credential/cred-1" for r in self.fake.requests))
        with self.assertRaisesRegex(RuntimeError, "not connected"):
            await self.mgr.disconnect_provider("anthropic")
        self.fake.integrations[0]["connections"] = [{"type": "env", "name": "ANTHROPIC_API_KEY"}]
        with self.assertRaisesRegex(RuntimeError, "environment variables"):
            await self.mgr.disconnect_provider("anthropic")

    async def test_key_flow_success_and_error(self) -> None:
        snap = await self.mgr.start(self.broadcast, "anthropic", "key")
        self.assertEqual(snap["state"], "wait_code")
        self.assertEqual(snap["status"], "awaiting_code")
        self.assertTrue(snap["active"])
        self.assertEqual(snap["methodType"], "key")
        self.assertTrue(snap["attemptId"])
        self._assert_last_event("wait_code")

        final = await self.mgr.submit_code(
            snap["attemptId"], "  sk-test  ", self.broadcast, on_success=self.on_success
        )
        self.assertEqual(final["state"], "success")
        self.assertEqual(final["status"], "success")
        self.assertFalse(final["active"])
        self.assertEqual(self.successes, 1)
        key_calls = [r for r in self.fake.requests if r[1] == "/api/integration/anthropic/connect/key"]
        self.assertEqual(len(key_calls), 1)
        self.assertEqual(key_calls[0][2], {"key": "sk-test"})
        self._assert_last_event("success")

        # Provider rejects the key -> error state with message
        self.fake.key_error = (400, {"message": "Invalid API key"})
        snap = await self.mgr.start(self.broadcast, "anthropic", "key")
        failed = await self.mgr.submit_code(snap["attemptId"], "wrong", self.broadcast)
        self.assertEqual(failed["state"], "error")
        self.assertIn("Invalid API key", failed["error"])
        self._assert_last_event("error")

    async def test_oauth_paste_flow_completes_after_status_poll(self) -> None:
        self.fake.oauth_start_mode = "code"
        self.fake.oauth_status["att-1"] = [
            {"status": "pending", "time": {"created": 1, "expires": 999}},
        ]
        snap = await self.mgr.start(self.broadcast, "openai", "oauth")
        self.assertEqual(snap["state"], "link")
        self.assertEqual(snap["status"], "awaiting_code")
        self.assertEqual(snap["url"], "https://auth.example.com/authorize?state=xyz")
        self.assertEqual(snap["attemptId"], "att-1")
        self.assertTrue(snap["active"])
        self._assert_last_event("link")

        # Wrong attempt id is rejected without calling OpenCode
        stale = await self.mgr.submit_code("att-other", "http://localhost/cb?code=abc", self.broadcast)
        self.assertEqual(stale["state"], "error")
        self.assertIn("expired", stale["error"].lower())

        # Restart and complete with the pasted redirect URL
        await self.mgr.cancel(self.broadcast)
        self.assertEqual(self.mgr.snapshot()["state"], "idle")
        self.assertIn("openai:att-1", self.fake.deleted)
        self.fake.oauth_status = {
            "att-2": [
                {"status": "pending", "time": {"created": 1, "expires": 999}},
                {"status": "complete", "time": {"created": 1, "expires": 999}},
            ]
        }
        snap = await self.mgr.start(self.broadcast, "openai", "oauth")
        self.assertEqual(snap["attemptId"], "att-2")
        final = await self.mgr.submit_code(
            snap["attemptId"], "http://localhost/cb?code=abc", self.broadcast, on_success=self.on_success
        )
        self.assertEqual(final["state"], "success")
        self.assertEqual(final["url"], "")
        self.assertEqual(self.successes, 1)
        complete_calls = [
            r for r in self.fake.requests
            if r[1] == "/api/integration/openai/connect/oauth/att-2/complete"
        ]
        self.assertEqual(complete_calls[0][2], {"code": "abc"})
        self._assert_last_event("success")

    async def test_oauth_redirect_url_reduced_to_code(self) -> None:
        self.fake.oauth_start_mode = "code"
        self.fake.oauth_status["att-1"] = [
            {"status": "pending", "time": {"created": 1, "expires": 999}},
        ]
        snap = await self.mgr.start(self.broadcast, "openai", "oauth")
        final = await self.mgr.submit_code(
            snap["attemptId"],
            "http://127.0.0.1:53682/callback?state=xyz&code=AbCd%2FEf",
            self.broadcast,
        )
        self.assertEqual(final["state"], "success")
        complete_calls = [
            r for r in self.fake.requests
            if r[1] == "/api/integration/openai/connect/oauth/att-1/complete"
        ]
        self.assertEqual(complete_calls[0][2], {"code": "AbCd/Ef"})

        await self.mgr.cancel(self.broadcast)
        self.fake.oauth_status["att-2"] = [
            {"status": "pending", "time": {"created": 1, "expires": 999}},
        ]
        snap = await self.mgr.start(self.broadcast, "openai", "oauth")
        final = await self.mgr.submit_code(snap["attemptId"], "AbCd/Ef", self.broadcast)
        self.assertEqual(final["state"], "success")
        complete_calls = [
            r for r in self.fake.requests
            if r[1] == "/api/integration/openai/connect/oauth/att-2/complete"
        ]
        self.assertEqual(complete_calls[0][2], {"code": "AbCd/Ef"})

    async def test_oauth_auto_poll_reaches_success(self) -> None:
        self.fake.oauth_start_mode = "auto"
        self.fake.oauth_status["att-1"] = [
            {"status": "pending", "time": {"created": 1, "expires": 999}},
            {"status": "complete", "time": {"created": 1, "expires": 999}},
        ]
        snap = await self.mgr.start(self.broadcast, "openai", "oauth")
        self.assertEqual(snap["state"], "link")
        ev = await self._wait_state("success")
        self.assertEqual(ev["login"]["providerId"], "openai")
        self.assertEqual(self.successes, 0)  # no callback supplied to start

    async def test_command_flow_extracts_link_and_cancels(self) -> None:
        self.fake.command_status["cmd-1"] = [
            {"status": "pending", "message": "Open https://device.example.com/code and enter ABCD", "time": {"created": 1, "expires": 999}}
        ]
        snap = await self.mgr.start(self.broadcast, "github", "device")
        self.assertEqual(snap["state"], "wait_code")
        self.assertEqual(snap["attemptId"], "cmd-1")
        ev = await self._wait_state("link")
        self.assertEqual(ev["url"], "https://device.example.com/code")
        self.assertEqual(ev["message"], "Open https://device.example.com/code and enter ABCD")

        # A code is not accepted for a command sign-in
        res = await self.mgr.submit_code("cmd-1", "ABCD", self.broadcast)
        self.assertEqual(res["state"], "error")

        await self.mgr.cancel(self.broadcast)
        self.assertIn("github:cmd-1", self.fake.deleted)
        self.assertEqual(self.mgr.snapshot()["state"], "idle")

    async def test_validation_and_unavailable_provider(self) -> None:
        snap = await self.mgr.start(self.broadcast, "anthropic", "key")
        res = await self.mgr.submit_code(snap["attemptId"], "   ", self.broadcast)
        self.assertEqual(res["state"], "error")
        self.assertIn("Paste", res["error"])

        # Cancel accepts the legacy cancel(broadcast) call style too
        await self.mgr.cancel(self.broadcast)
        self.assertEqual(self.mgr.snapshot()["status"], "idle")

        self.fake.integrations = []
        snap = await self.mgr.start(self.broadcast, "", "")
        self.assertEqual(snap["state"], "error")
        self.assertIn("No connectable provider", snap["error"])

    async def test_default_method_picks_first_provider_when_unspecified(self) -> None:
        snap = await self.mgr.start(self.broadcast)
        self.assertEqual(snap["providerId"], "anthropic")
        self.assertEqual(snap["methodId"], "key")
        self.assertEqual(snap["state"], "wait_code")


if __name__ == "__main__":
    unittest.main()
