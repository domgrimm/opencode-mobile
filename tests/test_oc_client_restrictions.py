"""Model and effort restriction tests for OCClient (PLAN 11.1)."""

from __future__ import annotations

import asyncio
import inspect
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from oc_client import OCClient  # noqa: E402


def base_routes() -> dict:
    return {
        ("GET", "/api/info"): {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}},
        ("GET", "/api/agent"): {
            "data": [
                {"id": "build", "name": "Build", "mode": "primary", "hidden": False, "permissions": []},
                {"id": "plan", "name": "Plan", "mode": "primary", "hidden": False, "permissions": []},
            ]
        },
        ("GET", "/api/model"): {
            "data": [
                {
                    "id": "echo", "modelID": "echo", "providerID": "stub", "name": "Stub Echo",
                    "enabled": True, "limit": {"context": 2000, "output": 500},
                    "variants": [{"id": "low"}, {"id": "high"}],
                },
                {
                    "id": "tool", "modelID": "tool", "providerID": "stub", "name": "Stub Tool",
                    "enabled": True, "limit": {"context": 4000, "output": 500},
                    "variants": [{"id": "high"}, {"id": "max"}],
                },
                {
                    "id": "free", "modelID": "free", "providerID": "opencode", "name": "Free",
                    "enabled": True, "limit": {"context": 1000, "output": 100},
                    "variants": [],
                },
            ]
        },
        ("GET", "/api/model/default"): {
            "data": {
                "id": "echo", "modelID": "echo", "providerID": "stub", "name": "Stub Echo",
                "variants": [{"id": "low"}, {"id": "high"}],
            }
        },
        ("GET", "/api/command"): {"data": []},
        ("GET", "/api/skill"): {"data": []},
        ("GET", "/api/provider"): {"data": [{"id": "stub", "name": "Stub", "activation": "enabled"}, {"id": "opencode", "activation": "enabled"}]},
        ("GET", "/api/integration"): {"data": []},
        ("GET", "/api/session/active"): {"data": {}},
        ("GET", "/api/session"): {"data": [], "cursor": {"previous": None, "next": None}},
    }


class FakeTransport:
    def __init__(self, routes: dict):
        self.routes = routes
        self.requests: list[tuple] = []
        self.closed = False
        self._close_event = asyncio.Event()

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        self.closed = True
        self._close_event.set()

    async def request(self, method, path, *, params=None, json_body=None, timeout=None):
        self.requests.append((method, path, params, json_body))
        route = self.routes.get((method, path))
        if callable(route):
            route = route(params, json_body)
        if inspect.isawaitable(route):
            route = await route
        if route is None:
            return 404, {"message": f"not found: {method} {path}"}
        if isinstance(route, tuple) and len(route) == 2 and isinstance(route[0], int):
            return route
        return 200, route

    @asynccontextmanager
    async def event_stream(self, path: str):
        async def gen():
            if not self.closed:
                await self._close_event.wait()
            if False:
                yield ""

        yield gen()


class ModelRestrictionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.routes = base_routes()
        self.transport = FakeTransport(self.routes)
        self.client = OCClient(cwd="/tmp", url="http://127.0.0.1:1", password="pw", transport=self.transport)
        await self.client.start()
        self.addAsyncCleanup(self.client.stop)

    def _own_session(self, sid: str, owner: str, model: dict) -> None:
        self.client._cache_session_info({
            "id": sid, "title": "Chat", "metadata": {"ownerUserId": owner}, "model": model,
            "location": {"directory": "/tmp"}, "time": {"created": 1, "updated": 1},
        })
        st = self.client._ensure_state(sid)
        st.owner_user_id = owner
        st.model = dict(model)
        self.routes[("POST", f"/api/session/{sid}/model")] = (204, None)
        self.routes[("POST", f"/api/session/{sid}/prompt")] = lambda _p, body: {
            "data": {"id": "msg_1", "sessionID": sid, "type": "user",
                     "time": {"created": 1000}, "payload": {"text": body["text"]}, "delivery": "steer"}
        }

    async def test_admins_are_unrestricted(self) -> None:
        self.client.set_model_restrictions(lambda _uid: [])
        self.assertTrue(self.client.check_model_allowed("admin", True, "stub/tool#max"))
        self.assertTrue(self.client.check_model_allowed("admin", True, "unknown/model"))
        self.assertIsNone(self.client.allowed_models("admin", True))
        self.assertTrue(self.client.check_model_allowed("admin", True, "stub/tool#max"))
        # Safe built-in agent ids are accepted by the server's set_mode restriction check.
        self.assertTrue(self.client.check_model_allowed("u1", False, "default"))
        self.assertTrue(self.client.check_model_allowed("u1", False, "plan"))
        self.assertFalse(self.client.check_model_allowed("u1", False, "ha-full-auto"))
        snap = self.client.snapshot(user_id="admin", is_admin=True)
        self.assertIsNone(snap["allowedModels"])
        self.assertEqual([m["id"] for m in snap["models"]], ["stub/echo", "stub/tool", "opencode/free"])

    async def test_unassigned_non_admin_gets_default_model_only(self) -> None:
        self.client.set_model_restrictions(lambda _uid: [])
        self.assertEqual(self.client.allowed_models("u1", False), ["stub/echo#default"])
        self.assertTrue(self.client.check_model_allowed("u1", False, "stub/echo#default"))
        self.assertTrue(self.client.check_model_allowed("u1", False, "stub/echo"))
        self.assertFalse(self.client.check_model_allowed("u1", False, "stub/echo#high"))
        self.assertFalse(self.client.check_model_allowed("u1", False, "stub/tool#high"))
        self.assertFalse(self.client.check_model_allowed("u1", False, "opencode/free"))

        snap = self.client.snapshot(user_id="u1", is_admin=False)
        self.assertEqual(snap["allowedModels"], ["stub/echo#default"])
        self.assertEqual([m["id"] for m in snap["models"]], ["stub/echo"])
        self.assertEqual(snap["models"][0]["variants"], ["default"])
        model_opt = next(o for o in snap["configOptions"] if o["id"] == "model")
        self.assertEqual([o["value"] for o in model_opt["options"]], ["stub/echo"])
        thought_opt = next(o for o in snap["configOptions"] if o["id"] == "thought_level")
        self.assertEqual(thought_opt["currentValue"], "default")

        self._own_session("ses_u1", "u1", {"id": "echo", "providerID": "stub", "variant": "default"})
        with self.assertRaises(PermissionError):
            await self.client.set_config_option(
                "model", "stub/tool#high", session_id="ses_u1", user_id="u1", is_admin=False
            )
        with self.assertRaises(PermissionError):
            await self.client.set_config_option(
                "thought_level", "high", session_id="ses_u1", user_id="u1", is_admin=False
            )
        self.assertEqual(
            [r for r in self.transport.requests if r[1] == "/api/session/ses_u1/model"], []
        )
        # Allowed default variant switch still works.
        await self.client.set_config_option(
            "thought_level", "default", session_id="ses_u1", user_id="u1", is_admin=False
        )
        model_calls = [r for r in self.transport.requests if r[1] == "/api/session/ses_u1/model"]
        self.assertEqual(model_calls[-1][3], {"model": {"id": "echo", "providerID": "stub", "variant": "default"}})

        with self.assertRaises(PermissionError):
            await self.client.new_session(
                user_id="u1", is_admin=False, model="stub/tool#high"
            )

        # Existing chat on a now-disallowed model is switched to an allowed entry on next message.
        self._own_session("ses_u1", "u1", {"id": "tool", "providerID": "stub", "variant": "high"})
        self.transport.requests.clear()
        res = await self.client.send_prompt("hi", session_id="ses_u1", user_id="u1", is_admin=False)
        self.assertFalse(res["queued"])
        paths = [r[1] for r in self.transport.requests if r[0] == "POST"]
        self.assertIn("/api/session/ses_u1/model", paths)
        self.assertLess(paths.index("/api/session/ses_u1/model"), paths.index("/api/session/ses_u1/prompt"))
        model_call = next(r for r in self.transport.requests if r[1] == "/api/session/ses_u1/model")
        self.assertEqual(model_call[3], {"model": {"id": "echo", "providerID": "stub", "variant": "default"}})

    async def test_assigned_user_filtering_validation_and_enforcement(self) -> None:
        self.client.set_model_restrictions(
            lambda uid: {
                "u2": [
                    "stub/echo#low",
                    "stub/tool#high",
                    "stub/missing#low",
                    "stub/echo#bogus",
                    "malformed",
                ]
            }.get(uid, [])
        )
        self.assertEqual(
            self.client.allowed_models("u2", False), ["stub/echo#low", "stub/tool#high"]
        )
        self.assertTrue(self.client.check_model_allowed("u2", False, "stub/echo#low"))
        self.assertTrue(self.client.check_model_allowed("u2", False, "stub/echo"))
        self.assertFalse(self.client.check_model_allowed("u2", False, "stub/echo#high"))
        self.assertTrue(self.client.check_model_allowed("u2", False, "stub/tool#high"))
        self.assertFalse(self.client.check_model_allowed("u2", False, "stub/tool#max"))
        self.assertFalse(self.client.check_model_allowed("u2", False, "opencode/free"))

        snap = self.client.snapshot(user_id="u2", is_admin=False)
        self.assertEqual(snap["allowedModels"], ["stub/echo#low", "stub/tool#high"])
        models = {m["id"]: m for m in snap["models"]}
        self.assertEqual(set(models), {"stub/echo", "stub/tool"})
        self.assertEqual(models["stub/echo"]["variants"], ["low"])
        self.assertEqual(models["stub/tool"]["variants"], ["high"])
        model_opt = next(o for o in snap["configOptions"] if o["id"] == "model")
        self.assertEqual([o["value"] for o in model_opt["options"]], ["stub/echo", "stub/tool"])

        self._own_session("ses_u2", "u2", {"id": "echo", "providerID": "stub", "variant": "low"})
        await self.client.set_config_option(
            "model", "stub/echo#low", session_id="ses_u2", user_id="u2", is_admin=False
        )
        call = [r for r in self.transport.requests if r[1] == "/api/session/ses_u2/model"][-1]
        self.assertEqual(call[3], {"model": {"id": "echo", "providerID": "stub", "variant": "low"}})

        await self.client.set_config_option(
            "model", "stub/tool#high", session_id="ses_u2", user_id="u2", is_admin=False
        )
        call = [r for r in self.transport.requests if r[1] == "/api/session/ses_u2/model"][-1]
        self.assertEqual(call[3], {"model": {"id": "tool", "providerID": "stub", "variant": "high"}})
        await self.client.set_config_option(
            "thought_level", "high", session_id="ses_u2", user_id="u2", is_admin=False
        )
        call = [r for r in self.transport.requests if r[1] == "/api/session/ses_u2/model"][-1]
        self.assertEqual(call[3], {"model": {"id": "tool", "providerID": "stub", "variant": "high"}})
        with self.assertRaises(PermissionError):
            await self.client.set_config_option(
                "thought_level", "low", session_id="ses_u2", user_id="u2", is_admin=False
            )

        # new_session carries the allowed model and variant.
        posted = []

        def create_session(_params, body):
            posted.append(body)
            return {
                "data": {
                    "id": "ses_new2", "title": "New Chat", "metadata": body.get("metadata") or {},
                    "model": body.get("model"),
                    "location": {"directory": "/tmp"}, "time": {"created": 1, "updated": 1},
                }
            }

        self.routes[("POST", "/api/session")] = create_session
        snap_new = await self.client.new_session(
            user_id="u2", is_admin=False, model="stub/tool#high"
        )
        self.assertEqual(snap_new["sessionId"], "ses_new2")
        self.assertEqual(posted[-1]["model"], {"id": "tool", "providerID": "stub", "variant": "high"})
        self.assertEqual(posted[-1]["metadata"], {"ownerUserId": "u2"})
        # A base model choice picks the user's allowed effort variant.
        snap_base = await self.client.new_session(user_id="u2", is_admin=False, model="stub/tool")
        self.assertEqual(snap_base["sessionId"], "ses_new2")
        self.assertEqual(posted[-1]["model"], {"id": "tool", "providerID": "stub", "variant": "high"})

        # A user with no entries still falls back to the default model only.
        self.assertEqual(self.client.allowed_models("u3", False), ["stub/echo#default"])
        self.assertFalse(self.client.check_model_allowed("u3", False, "stub/tool#high"))
        # Clearing the hook keeps the same default-only safety.
        self.client.set_model_restrictions(None)
        self.assertEqual(self.client.allowed_models("u2", False), ["stub/echo#default"])
        self.assertFalse(self.client.check_model_allowed("u2", False, "stub/tool#high"))


if __name__ == "__main__":
    unittest.main()
