"""Snapshot/hydration, message paging and SSE reconnect tests for OCClient."""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "opencode-mobile" / "app"
FIXTURES = ROOT / "opencode-mobile" / "tests" / "fixtures" / "sse"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import oc_client as oc_client_mod  # noqa: E402
from oc_client import OCClient  # noqa: E402


def base_routes() -> dict:
    return {
        ("GET", "/api/info"): {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}},
        ("GET", "/api/agent"): {
            "data": [
                {"id": "build", "name": "Build", "mode": "primary", "hidden": False, "permissions": []},
            ]
        },
        ("GET", "/api/model"): {
            "data": [
                {
                    "id": "text", "modelID": "text", "providerID": "stub", "name": "Stub Text",
                    "enabled": True, "variants": [], "limit": {"context": 100000, "output": 1000},
                }
            ]
        },
        ("GET", "/api/model/default"): {
            "data": {"id": "text", "modelID": "text", "providerID": "stub", "name": "Stub Text", "variants": []}
        },
        ("GET", "/api/command"): {"data": []},
        ("GET", "/api/skill"): {"data": []},
        ("GET", "/api/provider"): {"data": [{"id": "stub", "activation": "enabled"}]},
        ("GET", "/api/integration"): {"data": []},
        ("GET", "/api/session/active"): {"data": {}},
        ("GET", "/api/experimental/session/ses_h/context/usage"): (
            200, {"data": {"window": {"measured": 50, "limit": 100000}}}
        ),
    }


class FakeTransport:
    def __init__(self, routes: dict, scripts: list[list] | None = None):
        self.routes = routes
        self.scripts = list(scripts or [])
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
        script = self.scripts.pop(0) if self.scripts else []

        async def gen():
            for item in script:
                if isinstance(item, Exception):
                    raise item
                if isinstance(item, dict):
                    yield "data: " + json.dumps(item, separators=(",", ":"))
                    yield ""
                else:
                    yield item
            if not self.closed:
                await self._close_event.wait()

        yield gen()


async def wait_until(predicate, timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met in time")


class OCHydrationTests(unittest.IsolatedAsyncioTestCase):
    async def _start(self, transport: FakeTransport, **kwargs):
        client = OCClient(cwd="/tmp", url="http://127.0.0.1:1", password="pw", transport=transport, **kwargs)
        await client.start()
        self.addAsyncCleanup(client.stop)
        return client

    def _hydration_routes(self, sid: str, messages: list, *, messages_cursor: str | None = None,
                          permission: list | None = None, form: list | None = None,
                          inbox: list | None = None, active: dict | None = None,
                          diff: list | None = None) -> dict:
        routes = base_routes()
        info = {
            "id": sid, "projectID": "p", "title": "Hydrated Chat",
            "time": {"created": 1000, "updated": 2000},
            "location": {"directory": "/tmp"},
            "model": {"id": "text", "providerID": "stub", "variant": "default"},
            "agent": "build",
            "metadata": {"ownerUserId": "u1"},
            "cost": 0.01,
            "tokens": {"input": 10, "output": 5, "reasoning": 1, "cache": {"read": 0, "write": 0}},
        }
        routes[("GET", f"/api/session/{sid}")] = {"data": info}
        routes[("GET", f"/api/session/{sid}/message")] = lambda params, _body: {
            "data": list(messages) if not (params or {}).get("cursor") else list(params.get("_older", [])),
            "cursor": {"previous": None, "next": messages_cursor},
        }
        routes[("GET", f"/api/session/{sid}/permission")] = (200, {"data": list(permission or [])})
        routes[("GET", f"/api/session/{sid}/form")] = (200, {"data": list(form or [])})
        routes[("GET", f"/api/session/{sid}/inbox")] = (200, {"data": list(inbox or [])})
        routes[("GET", f"/api/session/{sid}/diff")] = (200, {"data": list(diff or [])})
        routes[("GET", "/api/session")] = {"data": [info], "cursor": {"previous": None, "next": None}}
        if active is not None:
            routes[("GET", "/api/session/active")] = {"data": active}
        return routes

    async def test_load_session_builds_timeline_truncates_and_pages_cursor(self) -> None:
        sid = "ses_h"
        messages_desc = [
            {"id": "msg_3", "type": "idle", "time": {"created": 3000}, "outcome": "succeeded"},
            {
                "id": "msg_2", "type": "assistant", "time": {"created": 2000},
                "agent": "build", "model": {"id": "text", "providerID": "stub"},
                "content": [
                    {"type": "reasoning", "text": "thinking it over"},
                    {"type": "text", "text": "Final answer"},
                    {"type": "tool", "id": "call_e", "name": "edit",
                     "state": {"status": "completed", "input": {"filePath": "foo.yaml", "text": "Y" * 12000},
                               "content": [{"type": "text", "text": "Z" * 12000}]},
                     "time": {"created": 2000}},
                ],
            },
            {"id": "msg_1", "type": "user", "time": {"created": 1000}, "text": "Please edit"},
        ]
        routes = self._hydration_routes(sid, messages_desc, messages_cursor="cur_older")
        older = [{"id": "msg_0", "type": "user", "time": {"created": 500}, "text": "Older message"}]
        base = routes[("GET", f"/api/session/{sid}/message")]

        def messages_route(params, body):
            if (params or {}).get("cursor"):
                return {"data": older, "cursor": {"previous": None, "next": None}}
            return base(params, body)

        routes[("GET", f"/api/session/{sid}/message")] = messages_route
        transport = FakeTransport(routes)
        old_limit = oc_client_mod.HISTORY_FETCH_LIMIT
        oc_client_mod.HISTORY_FETCH_LIMIT = 3
        self.addCleanup(setattr, oc_client_mod, "HISTORY_FETCH_LIMIT", old_limit)
        client = await self._start(transport)
        snap = await client.load_session(sid, title="Hydrated Chat")
        self.assertEqual(snap["sessionId"], sid)
        self.assertEqual(snap["title"], "Hydrated Chat")
        self.assertEqual(snap["timelineOffset"], 1)  # older cursor available
        types = [i["type"] for i in snap["timeline"]]
        self.assertEqual(types, ["user", "thought", "assistant", "tool_call"])
        self.assertEqual(snap["timeline"][0]["text"], "Please edit")
        self.assertEqual(snap["timeline"][1]["text"], "thinking it over")
        self.assertEqual(snap["timeline"][2]["text"], "Final answer")
        self.assertEqual(snap["timeline"][2]["messageId"], "msg_2")
        tool = snap["timeline"][3]
        self.assertEqual(tool["name"], "edit")
        self.assertEqual(tool["status"], "completed")
        self.assertIn("truncated", tool["rawOutput"])
        self.assertLess(len(tool["rawOutput"]), 9000)
        self.assertIn("truncated", tool["args"]["text"])
        self.assertEqual(snap["usage"]["used"], 50)
        self.assertEqual(snap["usage"]["size"], 100000)
        self.assertEqual(snap["pendingPermissions"], [])

        page = await client.get_older_history(1, session_id=sid)
        self.assertEqual([i["text"] for i in page["items"]], ["Older message"])
        self.assertEqual(page["timelineOffset"], 0)
        self.assertEqual(page["timelineTotal"], 5)
        older_calls = [
            r for r in transport.requests
            if r[1] == f"/api/session/{sid}/message" and (r[2] or {}).get("cursor")
        ]
        self.assertTrue(older_calls)
        self.assertEqual(older_calls[-1][2]["cursor"], "cur_older")
        self.assertNotIn("order", older_calls[-1][2])
        self.assertEqual(client.snapshot(session_id=sid)["timeline"][0]["text"], "Older message")

    async def test_windowed_first_frame_stays_small_and_paginates_locally(self) -> None:
        sid = "ses_h"
        messages = []
        for i in range(100):
            messages.append(
                {
                    "id": f"msg_{i:04d}",
                    "type": "assistant",
                    "time": {"created": 1000 + i},
                    "agent": "build",
                    "model": {"id": "text", "providerID": "stub"},
                    "content": [
                        {"type": "tool", "id": f"call_{i}", "name": "tool",
                         "state": {"status": "completed", "input": {"i": i},
                                   "content": [{"type": "text", "text": "X" * 9000}]},
                         "time": {"created": 1000 + i}}
                    ],
                }
            )
        routes = self._hydration_routes(sid, list(reversed(messages)))
        transport = FakeTransport(routes)
        client = await self._start(transport)
        snap = await client.load_session(sid)
        encoded = json.dumps({"type": "state_sync", "state": snap}).encode("utf-8")
        self.assertLess(len(encoded), 1_200_000)
        self.assertEqual(snap["timelineTotal"], 100)
        self.assertGreater(snap["timelineOffset"], 0)
        self.assertLess(len(snap["timeline"]), 100)
        self.assertGreater(len(snap["timeline"]), 0)
        self.assertTrue(all(len(i["rawOutput"]) < 9000 for i in snap["timeline"]))

        offset = snap["timelineOffset"]
        loaded = list(snap["timeline"])
        while offset > 0:
            page = await client.get_older_history(offset, session_id=sid)
            self.assertTrue(page["items"])
            self.assertLess(page["timelineOffset"], offset)
            loaded = page["items"] + loaded
            offset = page["timelineOffset"]
        self.assertEqual(len(loaded), 100)
        self.assertEqual(loaded[0]["toolCallId"], "call_0")
        self.assertEqual(loaded[-1]["toolCallId"], "call_99")

    async def test_reconnect_drops_stream_rehydrates_permissions_messages_and_status(self) -> None:
        sid = "ses_d751c9625ffehqLQukZnIeeeZV"
        fixture = json.loads((FIXTURES / "reconnect_state.json").read_text(encoding="utf-8"))
        self.assertEqual(fixture["sessionID"], sid)
        active = fixture["responses"]["GET /api/session/active"]["body"]["data"]
        permission = fixture["responses"]["GET /api/session/{id}/permission"]["body"]["data"]
        messages = [
            {"id": "msg_2", "type": "assistant", "time": {"created": 2000},
             "agent": "build", "model": {"id": "text", "providerID": "stub"},
             "content": [{"type": "text", "text": "Still running"}]},
            {"id": "msg_1", "type": "user", "time": {"created": 1000}, "text": "Run echo"},
        ]
        routes = self._hydration_routes(
            sid, messages, permission=permission, form=[], inbox=[], active=active
        )
        active_calls = {"n": 0}
        base_active = routes[("GET", "/api/session/active")]

        def active_route(params, body):
            active_calls["n"] += 1
            if active_calls["n"] == 1:
                return {"data": {}}
            return base_active

        routes[("GET", "/api/session/active")] = active_route

        script1 = [
            "data: " + json.dumps({"type": "session.execution.started", "data": {"sessionID": sid}}),
            "",
            ConnectionError("stream dropped"),
        ]
        transport = FakeTransport(routes, scripts=[script1, []])
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = OCClient(cwd="/tmp", url="http://127.0.0.1:1", password="pw", transport=transport)
        client._reconnect_min = 0.01
        client._reconnect_max = 0.05
        unsub = client.subscribe(on_event)
        self.addAsyncCleanup(client.stop)
        try:
            await client.start()
            await wait_until(lambda: any(e.get("type") == "permission_request" for e in events))
            self.assertTrue(any(e.get("type") == "turn_start" for e in events))
            # The stream dropped and reconnected; rehydration used the REST endpoints.
            paths = [r[1] for r in transport.requests]
            self.assertIn(f"/api/session/{sid}/permission", paths)
            self.assertIn(f"/api/session/{sid}/form", paths)
            self.assertIn(f"/api/session/{sid}/inbox", paths)
            self.assertIn("/api/session/active", paths)
            self.assertIn(f"/api/session/{sid}/message", paths)
            self.assertTrue(any(e.get("type") == "status" and e.get("connected") is False for e in events))
            snap = client.snapshot(session_id=sid)
            self.assertEqual(len(snap["pendingPermissions"]), 1)
            self.assertEqual(snap["pendingPermissions"][0]["requestId"], permission[0]["id"])
            self.assertEqual(snap["pendingPermissions"][0]["toolCall"]["name"], "shell")
            self.assertIn(sid, snap["runningSessionIds"])
            self.assertIn(sid, snap["waitingSessionIds"])
            self.assertTrue(snap["isRunning"])
            self.assertEqual([i["type"] for i in snap["timeline"]], ["user", "assistant"])
            self.assertTrue(any(e.get("type") == "state_sync" for e in events))
        finally:
            unsub()

    async def test_reconnect_restores_pending_form_and_queue(self) -> None:
        sid = "ses_formq"
        question_event = next(
            json.loads(line) for line in (FIXTURES / "question_form.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip() and json.loads(line)["type"] == "form.created"
        )
        form = question_event["data"]["form"]
        form = {**form, "sessionID": sid, "metadata": {"kind": "question", "tool": {"messageID": "msg_2", "id": "call_stub_1"}}}
        queued_item = {
            "id": "msg_queued", "sessionID": sid, "type": "user",
            "time": {"created": 2500},
            "payload": {"text": "Next question"},
            "delivery": "queue",
        }
        messages = [
            {"id": "msg_2", "type": "assistant", "time": {"created": 2000},
             "agent": "build", "model": {"id": "text", "providerID": "stub"},
             "content": [{"type": "text", "text": "Asking a question"}]},
            {"id": "msg_1", "type": "user", "time": {"created": 1000}, "text": "Ask me"},
        ]
        routes = self._hydration_routes(
            sid, messages, form=[form], inbox=[queued_item], active={sid: {"type": "running"}}
        )
        active_calls = {"n": 0}
        base_active = routes[("GET", "/api/session/active")]

        def active_route(params, body):
            active_calls["n"] += 1
            if active_calls["n"] == 1:
                return {"data": {}}
            return base_active

        routes[("GET", "/api/session/active")] = active_route
        script1 = [
            "data: " + json.dumps({"type": "session.execution.started", "data": {"sessionID": sid}}),
            "",
            ConnectionError("drop"),
        ]
        transport = FakeTransport(routes, scripts=[script1, []])
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = OCClient(cwd="/tmp", url="http://127.0.0.1:1", password="pw", transport=transport)
        client._reconnect_min = 0.01
        client._reconnect_max = 0.05
        unsub = client.subscribe(on_event)
        self.addAsyncCleanup(client.stop)
        try:
            await client.start()
            await wait_until(lambda: any(e.get("type") == "queue_update" for e in events))
            self.assertTrue(
                any(
                    e.get("type") == "tool_call" and e["toolCall"]["name"] == "ask_question"
                    for e in events
                )
            )
            snap = client.snapshot(session_id=sid)
            self.assertIn(sid, snap["waitingSessionIds"])
            self.assertEqual(len(snap["queuedPrompts"]), 1)
            self.assertEqual(snap["queuedPrompts"][0]["text"], "Next question")
            self.assertTrue(any(i.get("name") == "ask_question" for i in snap["timeline"]))
        finally:
            unsub()


if __name__ == "__main__":
    unittest.main()
