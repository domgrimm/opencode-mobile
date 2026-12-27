"""Replay the Phase 0 SSE fixtures through the OpenCode adapter and check UI events."""

from __future__ import annotations

import asyncio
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

from oc_client import OCClient  # noqa: E402


def fixture_lines(name: str) -> list[str]:
    lines: list[str] = []
    raw_text = (FIXTURES / name).read_text(encoding="utf-8")
    for raw in raw_text.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        lines.append("data: " + raw)
        lines.append("")
    return lines


def fixture_events(name: str) -> list[dict]:
    out = []
    for raw in (FIXTURES / name).read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if raw:
            out.append(json.loads(raw))
    return out


def events_to_lines(events: list[dict]) -> list[str]:
    lines: list[str] = []
    for ev in events:
        lines.append("data: " + json.dumps(ev, separators=(",", ":")))
        lines.append("")
    return lines


def default_routes() -> dict:
    return {
        ("GET", "/api/info"): {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}},
        ("GET", "/api/agent"): {
            "location": {"directory": "/tmp"},
            "data": [
                {"id": "build", "name": "Build", "mode": "primary", "hidden": False, "permissions": []},
                {"id": "plan", "name": "Plan", "mode": "primary", "hidden": False, "permissions": []},
            ],
        },
        ("GET", "/api/model"): {
            "data": [
                {
                    "id": "text",
                    "modelID": "text",
                    "providerID": "stub",
                    "name": "Stub Text",
                    "enabled": True,
                    "variants": [],
                    "limit": {"context": 1000, "output": 100},
                },
                {
                    "id": "echo",
                    "modelID": "echo",
                    "providerID": "stub",
                    "name": "Stub Echo",
                    "enabled": True,
                    "variants": [],
                    "limit": {"context": 1000, "output": 100},
                },
            ]
        },
        ("GET", "/api/model/default"): {
            "data": {"id": "echo", "modelID": "echo", "providerID": "stub", "name": "Stub Echo", "variants": []}
        },
        ("GET", "/api/command"): {"data": [{"name": "init", "description": "Init"}]},
        ("GET", "/api/skill"): {"data": []},
        ("GET", "/api/provider"): {"data": [{"id": "stub", "activation": "enabled"}]},
        ("GET", "/api/integration"): {"data": []},
        ("GET", "/api/session/active"): {"data": {}},
    }


class FakeTransport:
    def __init__(self, routes: dict | None = None, scripts: list[list] | None = None):
        self.routes = routes if routes is not None else default_routes()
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


class FakeNotifier:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def notify(self, title: str, message: str) -> bool:
        self.calls.append((title, message))
        return True


class OCEventsTests(unittest.IsolatedAsyncioTestCase):
    async def _start_client(self, transport: FakeTransport, notifier=None):
        client = OCClient(
            cwd="/tmp",
            url="http://127.0.0.1:1",
            password="pw",
            transport=transport,
            notifier=notifier,
        )
        await client.start()
        self.addAsyncCleanup(client.stop)
        return client

    async def test_text_fixture_maps_to_chunks_and_turn_end(self) -> None:
        transport = FakeTransport(scripts=[fixture_lines("text.jsonl")])
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = await self._start_client(transport)
        unsub = client.subscribe(on_event)
        try:
            await wait_until(lambda: any(e.get("type") == "turn_end" for e in events))
            sid = "ses_d751e1dbaffeWr8HOChTMXSBuQ"
            turn_starts = [e for e in events if e.get("type") == "turn_start"]
            self.assertEqual(len(turn_starts), 1)
            self.assertEqual(turn_starts[0]["userItem"]["text"], "Say hello in one sentence.")
            self.assertRegex(turn_starts[0]["userItem"]["timestamp"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            thoughts = [e["text"] for e in events if e.get("type") == "thought_chunk"]
            self.assertEqual(thoughts, ["Let me think about this."])
            chunks = [e["text"] for e in events if e.get("type") == "assistant_chunk"]
            self.assertEqual(chunks, ["Hello from the ", "stub. The answe", "r is 42."])
            self.assertTrue(all(e.get("sessionId") == sid for e in events if e.get("type") == "assistant_chunk"))
            self.assertTrue(any(e.get("type") == "assistant_chunk" and e.get("messageId") for e in events))
            usage_events = [e for e in events if e.get("type") == "usage_update"]
            self.assertTrue(usage_events)
            self.assertEqual(usage_events[-1]["usage"]["used"], 49)
            self.assertEqual(usage_events[-1]["usage"]["size"], 1000)
            turn_end = next(e for e in events if e.get("type") == "turn_end")
            self.assertEqual(turn_end["stopReason"], "end_turn")
            snap = client.snapshot(session_id=sid)
            self.assertFalse(snap["isRunning"])
            self.assertEqual(
                [(i["type"], i["text"]) for i in snap["timeline"]],
                [
                    ("user", "Say hello in one sentence."),
                    ("thought", "Let me think about this."),
                    ("assistant", "Hello from the stub. The answer is 42."),
                ],
            )
        finally:
            unsub()

    async def test_tool_call_fixture_maps_lifecycle(self) -> None:
        transport = FakeTransport(
            routes={
                **default_routes(),
                ("GET", "/api/session/active"): {"data": {}},
            },
            scripts=[fixture_lines("tool_call.jsonl")],
        )
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = await self._start_client(transport)
        unsub = client.subscribe(on_event)
        try:
            await wait_until(lambda: any(e.get("type") == "turn_end" for e in events))
            tool_events = [e["toolCall"] for e in events if e.get("type") == "tool_call"]
            self.assertGreaterEqual(len(tool_events), 3)
            self.assertTrue(any(t["status"] == "in_progress" for t in tool_events))
            final = tool_events[-1]
            self.assertEqual(final["toolCallId"], "call_stub_1")
            self.assertEqual(final["name"], "read")
            self.assertEqual(final["status"], "completed")
            self.assertEqual(final["args"], {"path": "/workspace/scratch.txt"})
            self.assertIn("hello spike scratch file", final["rawOutput"])
            self.assertIn("content", final)
            # Tool card appears between user and assistant text.
            snap = client.snapshot(session_id="ses_d751d54feffeLJAyloiY2DWBuj")
            self.assertEqual([i["type"] for i in snap["timeline"]], ["user", "tool_call", "assistant"])
            self.assertEqual(snap["timeline"][1]["status"], "completed")
        finally:
            unsub()

    async def test_permission_fixture_maps_ask_reply_and_response(self) -> None:
        events_src = fixture_events("permission_ask.jsonl")
        ask_idx = next(i for i, e in enumerate(events_src) if e["type"] == "permission.asked")
        sid = events_src[ask_idx]["data"]["sessionID"]
        req_id = events_src[ask_idx]["data"]["id"]
        routes = default_routes()
        routes[("POST", f"/api/session/{sid}/permission/{req_id}/reply")] = (204, None)
        transport = FakeTransport(routes=routes, scripts=[events_to_lines(events_src[: ask_idx + 1])])
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = await self._start_client(transport)
        unsub = client.subscribe(on_event)
        try:
            await wait_until(
                lambda: any(e.get("type") == "permission_request" for e in events)
            )
            snap = client.snapshot(session_id=sid)
            self.assertEqual(len(snap["pendingPermissions"]), 1)
            perm = snap["pendingPermissions"][0]
            self.assertEqual(perm["requestId"], req_id)
            self.assertEqual(perm["sessionId"], sid)
            self.assertEqual(perm["toolCall"]["name"], "shell")
            self.assertEqual(
                [o["optionId"] for o in perm["options"]], ["once", "always", "reject"]
            )
            self.assertIn(sid, client.snapshot()["waitingSessionIds"])

            ok = await client.respond_permission(req_id, "once")
            self.assertTrue(ok)
            post = [r for r in transport.requests if r[0] == "POST"]
            self.assertEqual(post[-1][1], f"/api/session/{sid}/permission/{req_id}/reply")
            self.assertEqual(post[-1][3], {"decision": "once"})
            self.assertTrue(any(e.get("type") == "permission_resolved" and e["requestId"] == req_id for e in events))
            self.assertEqual(client.snapshot(session_id=sid)["pendingPermissions"], [])

            # Decision mapping for always/reject/cancelled.
            self.assertEqual(client._permission_decision("always", False), "always")
            self.assertEqual(client._permission_decision("reject", False), "reject")
            self.assertEqual(client._permission_decision(None, True), "reject")
        finally:
            unsub()

    async def test_permission_replied_fixture_full_replay(self) -> None:
        transport = FakeTransport(scripts=[fixture_lines("permission_ask.jsonl")])
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = await self._start_client(transport)
        unsub = client.subscribe(on_event)
        try:
            await wait_until(lambda: any(e.get("type") == "turn_end" for e in events))
            resolved = [e for e in events if e.get("type") == "permission_resolved"]
            self.assertEqual(resolved[0]["optionId"], "once")
            self.assertEqual(client._pending_permissions, {})
            snap = client.snapshot(session_id="ses_d751d4707ffeSR5VBbqofcSXtM")
            self.assertEqual(snap["pendingPermissions"], [])
            tool = next(i for i in snap["timeline"] if i["type"] == "tool_call")
            self.assertEqual(tool["name"], "shell")
            self.assertEqual(tool["status"], "completed")
            self.assertIn("permission-test", tool["rawOutput"])
            self.assertEqual(snap["timeline"][-1]["type"], "assistant")
        finally:
            unsub()

    async def test_question_form_fixture_rebuilds_ask_question_and_respond_form(self) -> None:
        events_src = fixture_events("question_form.jsonl")
        created_idx = next(i for i, e in enumerate(events_src) if e["type"] == "form.created")
        sid = events_src[created_idx]["data"]["form"]["sessionID"]
        form_id = events_src[created_idx]["data"]["form"]["id"]
        notifier = FakeNotifier()
        routes = default_routes()
        routes[("POST", f"/api/session/{sid}/form/{form_id}/reply")] = (204, None)
        transport = FakeTransport(routes=routes, scripts=[events_to_lines(events_src[: created_idx + 1])])
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = await self._start_client(transport, notifier=notifier)
        unsub = client.subscribe(on_event)
        try:
            await wait_until(lambda: any(e.get("type") == "tool_call" and e["toolCall"]["name"] == "ask_question" for e in events))
            tool = next(e["toolCall"] for e in events if e.get("type") == "tool_call" and e["toolCall"]["name"] == "ask_question")
            self.assertEqual(tool["toolCallId"], "call_stub_1")
            self.assertEqual(tool["status"], "in_progress")
            self.assertEqual(tool["args"]["questions"][0]["key"], "q0")
            self.assertEqual(tool["args"]["questions"][0]["question"], "Which color?")
            self.assertEqual(tool["args"]["questions"][0]["options"], ["Red", "Blue"])
            snap = client.snapshot(session_id=sid)
            self.assertIn(sid, snap["waitingSessionIds"])
            callts = [m for _, m in notifier.calls]
            self.assertTrue(any("Needs your answer" in m for m in callts))

            ok = await client.respond_form(form_id, "Red")
            self.assertTrue(ok)
            post = [r for r in transport.requests if r[0] == "POST"]
            self.assertEqual(post[-1][1], f"/api/session/{sid}/form/{form_id}/reply")
            self.assertEqual(post[-1][3], {"answer": {"q0": "Red"}})
            self.assertNotIn(sid, client.snapshot(session_id=sid)["waitingSessionIds"])
            updated = next(e["toolCall"] for e in events if e.get("type") == "tool_call" and e["toolCall"]["status"] == "completed")
            self.assertEqual(updated["name"], "ask_question")
        finally:
            unsub()

    async def test_custom_form_field_keys_and_option_values(self) -> None:
        sid = "ses_custom_form"
        form_id = "frm_custom"
        routes = default_routes()
        routes[("POST", f"/api/session/{sid}/form/{form_id}/reply")] = (204, None)
        transport = FakeTransport(routes=routes)
        client = await self._start_client(transport)
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        unsub = client.subscribe(on_event)
        try:
            await client._handle_event({"type": "form.created", "data": {"form": {
                "id": form_id,
                "sessionID": sid,
                "title": "Web Search",
                "metadata": {"kind": "form", "tool": {"id": "call_ws_1"}},
                "fields": [{
                    "key": "choice",
                    "title": "Search provider",
                    "description": "Choose an option",
                    "type": "string",
                    "options": [
                        {"value": "allow_defaults", "label": "Allow search via Exa, Firecrawl"},
                        {"value": "disable", "label": "Disable web search"},
                    ],
                }],
            }}})
            tool = next(e["toolCall"] for e in events if e.get("type") == "tool_call")
            self.assertEqual(tool["args"]["questions"][0]["key"], "choice")
            self.assertEqual(
                tool["args"]["questions"][0]["options"],
                ["Allow search via Exa, Firecrawl", "Disable web search"],
            )

            # Submit using the real key + label -> mapped to value.
            ok = await client.respond_form(form_id, {"choice": "Allow search via Exa, Firecrawl"})
            self.assertTrue(ok)
            post = [r for r in transport.requests if r[0] == "POST"]
            self.assertEqual(post[-1][3], {"answer": {"choice": "allow_defaults"}})

            # Re-create form and verify a stale client sending q0 + label still works.
            await client._handle_event({"type": "form.created", "data": {"form": {
                "id": form_id,
                "sessionID": sid,
                "title": "Web Search",
                "metadata": {"kind": "form", "tool": {"id": "call_ws_2"}},
                "fields": [{
                    "key": "choice",
                    "title": "Search provider",
                    "description": "Choose an option",
                    "type": "string",
                    "options": [
                        {"value": "allow_defaults", "label": "Allow search via Exa, Firecrawl"},
                        {"value": "disable", "label": "Disable web search"},
                    ],
                }],
            }}})
            ok = await client.respond_form(form_id, {"q0": "Disable web search"})
            self.assertTrue(ok)
            post = [r for r in transport.requests if r[0] == "POST"]
            self.assertEqual(post[-1][3], {"answer": {"choice": "disable"}})
        finally:
            unsub()

    async def test_question_form_full_fixture_completes(self) -> None:
        transport = FakeTransport(scripts=[fixture_lines("question_form.jsonl")])
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = await self._start_client(transport)
        unsub = client.subscribe(on_event)
        try:
            await wait_until(lambda: any(e.get("type") == "turn_end" for e in events))
            sid = "ses_d751cbda4ffesONlQMH1XvdQf9"
            snap = client.snapshot(session_id=sid)
            self.assertEqual(snap["waitingSessionIds"], [])
            ask = [i for i in snap["timeline"] if i.get("type") == "tool_call"]
            self.assertEqual(ask[-1]["status"], "completed")
            self.assertEqual([i["type"] for i in snap["timeline"]], ["user", "tool_call", "assistant"])
        finally:
            unsub()

    async def test_notifications_only_when_unviewed(self) -> None:
        notifier = FakeNotifier()
        transport = FakeTransport()
        client = await self._start_client(transport, notifier=notifier)
        sid = "ses_notify"
        await client._handle_event({"type": "permission.asked", "data": {
            "id": "per_1", "sessionID": sid, "action": "shell", "resources": ["echo hi"]
        }})
        await client._handle_event({"type": "form.created", "data": {"form": {
            "id": "frm_1", "sessionID": sid, "title": "Questions",
            "metadata": {"tool": {"id": "call_1"}},
            "fields": [{"key": "q0", "title": "Color", "description": "Which?", "type": "string",
                        "options": [{"value": "Red", "label": "Red"}]}],
        }}})
        await client._handle_event({"type": "session.execution.started", "data": {"sessionID": sid}})
        await client._handle_event({"type": "session.execution.succeeded", "data": {"sessionID": sid}})
        for _ in range(30):
            if len(notifier.calls) >= 3:
                break
            await asyncio.sleep(0.01)
        messages = [m for _, m in notifier.calls]
        self.assertTrue(any(m.startswith("Needs approval") for m in messages))
        self.assertTrue(any(m.startswith("Needs your answer") for m in messages))
        # While still waiting for input, the turn end does not fire "Finished".
        self.assertFalse(any(m.startswith("Finished") for m in messages))

        notifier.calls.clear()
        client.set_view_checker(lambda _sid: True)
        await client._handle_event({"type": "permission.asked", "data": {
            "id": "per_2", "sessionID": sid, "action": "shell", "resources": ["ls"]
        }})
        await client._handle_event({"type": "form.created", "data": {"form": {
            "id": "frm_2", "sessionID": sid, "title": "Questions",
            "fields": [{"key": "q0", "title": "Q", "description": "Q", "type": "string"}],
        }}})
        await client._handle_event({"type": "session.execution.failed", "data": {
            "sessionID": sid, "error": {"message": "boom"}
        }})
        await asyncio.sleep(0.05)
        self.assertEqual(notifier.calls, [])

        client.set_view_checker(lambda _sid: False)
        await client._handle_event({"type": "session.execution.succeeded", "data": {"sessionID": "ses_other"}})
        for _ in range(30):
            if notifier.calls:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(notifier.calls[-1], ("OpenCode", "Finished: New Chat"))

    async def test_child_session_and_retry_compaction_events(self) -> None:
        transport = FakeTransport(
            routes={**default_routes(), ("GET", "/api/session"): {"data": [], "cursor": {"next": None, "previous": None}}}
        )
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        client = await self._start_client(transport)
        unsub = client.subscribe(on_event)
        client.active_session_id = "ses_parent"
        try:
            await client._handle_event({"type": "session.created", "data": {
                "sessionID": "ses_parent", "parentID": None, "title": "Parent", "projectID": "p", "location": {"directory": "/tmp"}
            }})
            await client._handle_event({"type": "session.created", "data": {
                "sessionID": "ses_child", "parentID": "ses_parent", "title": "Worker", "projectID": "p", "location": {"directory": "/tmp"}
            }})
            client._session_states["ses_child"] = None  # ensure not used as a viewer session

            await client._handle_event({"type": "session.execution.started", "data": {"sessionID": "ses_parent"}})
            await client._handle_event({"type": "session.execution.started", "data": {"sessionID": "ses_child"}})
            bg = [e for e in events if e.get("type") == "background_update"]
            self.assertTrue(bg)
            self.assertTrue(any(act["kind"] == "subagent" for act in bg[-1]["backgroundActivities"]))
            self.assertEqual(bg[-1]["sessionId"], "ses_parent")
            # Child text must not pollute the parent timeline.
            await client._handle_event({"type": "session.text.delta", "data": {
                "sessionID": "ses_child", "assistantMessageID": "msg_child", "ordinal": 0, "delta": "child text"
            }})
            self.assertFalse(any(i.get("text") == "child text" for i in client.snapshot(session_id="ses_parent")["timeline"]))
            await client._handle_event({"type": "session.execution.succeeded", "data": {"sessionID": "ses_child"}})
            bg = [e for e in events if e.get("type") == "background_update"]
            self.assertEqual(bg[-1]["backgroundActivities"], [])

            await client._handle_event({"type": "session.retry.scheduled", "data": {
                "sessionID": "ses_parent", "assistantMessageID": "msg_a", "attempt": 2,
                "at": 1797626444000, "error": {"type": "rate_limit", "message": "slow down"}
            }})
            bg = [e for e in events if e.get("type") == "background_update"]
            self.assertTrue(any(a["kind"] == "retry" for a in bg[-1]["backgroundActivities"]))
            await client._handle_event({"type": "session.compaction.started", "data": {
                "sessionID": "ses_parent", "reason": "auto"
            }})
            bg = [e for e in events if e.get("type") == "background_update"]
            self.assertTrue(any(a["kind"] == "compaction" for a in bg[-1]["backgroundActivities"]))
            await client._handle_event({"type": "session.compaction.ended", "data": {
                "sessionID": "ses_parent", "reason": "auto", "text": "Summary"
            }})
            bg = [e for e in events if e.get("type") == "background_update"]
            comp = next(a for a in bg[-1]["backgroundActivities"] if a["kind"] == "compaction")
            self.assertEqual(comp["state"], "completed")
            self.assertEqual(comp["message"], "Summary")
        finally:
            client._session_states.pop("ses_child", None)
            unsub()


if __name__ == "__main__":
    unittest.main()
