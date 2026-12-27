"""High-level OCClient command mapping tests (REST calls and UI events)."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from oc_client import OCClient, MAX_ATTACHMENT_BASE64_CHARS  # noqa: E402
import oc_client as oc_client_mod  # noqa: E402


def base_routes(session_dir: str = "/tmp") -> dict:
    return {
        ("GET", "/api/info"): {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}},
        ("GET", "/api/agent"): {
            "location": {"directory": session_dir},
            "data": [
                {"id": "build", "name": "Build", "mode": "primary", "hidden": False, "permissions": []},
                {"id": "plan", "name": "Plan", "mode": "primary", "hidden": False, "permissions": []},
                {"id": "general", "name": "General", "mode": "subagent", "hidden": False, "permissions": []},
            ],
        },
        ("GET", "/api/model"): {
            "location": {"directory": session_dir},
            "data": [
                {
                    "id": "echo", "modelID": "echo", "providerID": "stub", "name": "Stub Echo",
                    "enabled": True, "limit": {"context": 2000, "output": 500},
                    "variants": [{"id": "low"}, {"id": "high"}],
                },
                {
                    "id": "tool", "modelID": "tool", "providerID": "stub", "name": "Stub Tool",
                    "enabled": True, "limit": {"context": 4000, "output": 500},
                    "variants": [{"id": "low"}, {"id": "high"}],
                },
            ],
        },
        ("GET", "/api/model/default"): {
            "location": {"directory": session_dir},
            "data": {
                "id": "echo", "modelID": "echo", "providerID": "stub", "name": "Stub Echo",
                "variants": [{"id": "low"}, {"id": "high"}],
            },
        },
        ("GET", "/api/command"): {"data": [{"name": "init", "description": "Initialize"}]},
        ("GET", "/api/skill"): {"data": [{"id": "ha", "name": "ha-skill", "description": "HA skill", "path": "/x", "content": ""}]},
        ("GET", "/api/provider"): {"data": [{"id": "stub", "name": "Stub Provider", "activation": "enabled"}]},
        ("GET", "/api/integration"): {"data": []},
        ("GET", "/api/session/active"): {"data": {}},
        ("GET", "/api/session"): {"data": [], "cursor": {"previous": None, "next": None}},
        ("GET", "/api/mcp"): {"location": {"directory": session_dir}, "data": [{"name": "home-assistant", "status": {"type": "connected"}}]},
        ("GET", "/api/plugin"): {"location": {"directory": session_dir}, "data": [{"id": "ha", "state": {"status": "active"}}]},
        ("GET", "/api/debug/location"): [{"directory": session_dir}],
        ("GET", "/api/experimental/usage/limits"): {"location": {"directory": session_dir}, "data": {
            "workspace": {"id": "w", "name": "W", "usageURL": "http://x"},
            "go": {
                "rolling": {"percent": 25, "limited": False, "resetsAt": 1797626444000},
                "weekly": {"percent": 50, "limited": False, "resetsAt": 1797626444000},
                "monthly": {"percent": 75, "limited": False, "resetsAt": 1797626444000},
            },
            "budgets": [{"id": "b1", "limit": 10, "spent": 2.5, "resetsAt": 1797626444000}],
        }},
        ("GET", "/api/experimental/session/stats"): {"data": {"sessions": 2, "prompts": 3, "cost": 0, "models": [
            {"model": {"id": "echo", "providerID": "stub"}, "steps": 3, "tokens": {"input": 100, "output": 20, "reasoning": 5, "cache": {"read": 10, "write": 2}}, "cost": 0.25},
            {"model": {"id": "claude", "providerID": "anthropic"}, "steps": 1, "tokens": {"input": 50, "output": 10, "reasoning": 0, "cache": {"read": 0, "write": 0}}, "cost": 0.5},
        ]}},
    }


def add_session_routes(routes: dict, sid: str, *, info: dict | None = None, messages: list | None = None,
                       permission: list | None = None, form: list | None = None,
                       inbox: list | None = None, diff: list | None = None) -> None:
    info = info or {
        "id": sid,
        "projectID": "p",
        "title": "Test Chat",
        "time": {"created": 1797626444000, "updated": 1797626444000},
        "location": {"directory": routes.get("_dir", "/tmp")},
        "model": {"id": "echo", "providerID": "stub", "variant": "default"},
        "cost": 0,
        "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
    }
    routes[("GET", f"/api/session/{sid}")] = {"data": info}
    routes[("GET", f"/api/session/{sid}/message")] = {
        "data": list(messages or []),
        "cursor": {"previous": None, "next": None},
    }
    routes[("GET", f"/api/session/{sid}/permission")] = (200, {"data": list(permission or [])})
    routes[("GET", f"/api/session/{sid}/form")] = (200, {"data": list(form or [])})
    routes[("GET", f"/api/session/{sid}/inbox")] = (200, {"data": list(inbox or [])})
    routes[("GET", f"/api/session/{sid}/diff")] = (200, {"data": list(diff or [])})
    routes[("GET", f"/api/experimental/session/{sid}/context/usage")] = (
        200,
        {"data": {"window": {"measured": 10, "limit": 2000}}},
    )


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

    def calls(self, method: str, path: str):
        return [r for r in self.requests if r[0] == method and r[1] == path]


class OCCommandTests(unittest.IsolatedAsyncioTestCase):
    async def _start(self, transport: FakeTransport):
        client = OCClient(cwd="/tmp", url="http://127.0.0.1:1", password="pw", transport=transport)
        await client.start()
        self.addAsyncCleanup(client.stop)
        return client

    async def test_session_lifecycle_list_pin_rename_delete_fork(self) -> None:
        routes = base_routes()
        routes["_dir"] = "/tmp"
        state = {
            "sessions": {
                "ses_new": {
                    "id": "ses_new", "projectID": "p", "title": "New Chat",
                    "time": {"created": 1000, "updated": 2000},
                    "location": {"directory": "/tmp"},
                    "metadata": {}, "cost": 0,
                    "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
                },
                "ses_other": {
                    "id": "ses_other", "projectID": "p", "title": "Older",
                    "time": {"created": 500, "updated": 600},
                    "location": {"directory": "/tmp"},
                    "metadata": {"pinned": True}, "cost": 0,
                    "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
                },
            }
        }

        def post_session(_params, body):
            sid = "ses_new"
            info = dict(state["sessions"][sid])
            info["metadata"] = body.get("metadata") or {}
            info["model"] = body.get("model")
            info["agent"] = body.get("agent")
            state["sessions"][sid] = info
            state["last_post_body"] = body
            return {"data": info}

        def get_sessions(params, _body):
            items = list(state["sessions"].values())
            state["last_list_params"] = params
            return {"data": items, "cursor": {"previous": None, "next": None}}

        def patch_session(sid):
            def _patch(_params, body):
                info = state["sessions"].setdefault(sid, {"id": sid, "time": {"created": 1}})
                if "title" in body:
                    info["title"] = body.get("title") or ""
                if "metadata" in body:
                    info["metadata"] = body["metadata"]
                return (204, None)
            return _patch

        def get_session(sid):
            return lambda _params, _body: {"data": state["sessions"].get(sid, {"id": sid, "title": "Test Chat",
                                                                                "time": {"created": 1},
                                                                                "location": {"directory": "/tmp"},
                                                                                "metadata": {}})}

        def delete_session(sid):
            def _del(_params, _body):
                state["sessions"].pop(sid, None)
                return (204, None)
            return _del

        routes.update({
            ("POST", "/api/session"): post_session,
            ("GET", "/api/session"): get_sessions,
            ("GET", "/api/session/ses_new"): get_session("ses_new"),
            ("GET", "/api/session/ses_other"): get_session("ses_other"),
            ("PATCH", "/api/session/ses_other"): patch_session("ses_other"),
            ("PATCH", "/api/session/ses_new"): patch_session("ses_new"),
            ("DELETE", "/api/session/ses_other"): delete_session("ses_other"),
        })
        add_session_routes(routes, "ses_new")

        def fork_src(_params, body):
            forked = {
                "id": "ses_fork", "projectID": "p", "title": "New Chat (fork)",
                "time": {"created": 3000, "updated": 3000},
                "location": {"directory": "/tmp"}, "metadata": {"ownerUserId": "u1"},
                "cost": 0,
                "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
            }
            state["sessions"]["ses_fork"] = forked
            state["last_fork_body"] = body
            return {"data": forked}

        routes[("POST", "/api/session/ses_new/fork")] = fork_src
        routes[("GET", "/api/session/ses_fork")] = get_session("ses_fork")
        routes[("PATCH", "/api/session/ses_fork")] = patch_session("ses_fork")
        add_session_routes(routes, "ses_fork")
        transport = FakeTransport(routes)
        client = await self._start(transport)

        snap = await client.new_session(user_id="u1", is_admin=False)
        self.assertEqual(snap["sessionId"], "ses_new")
        posted = state["last_post_body"]
        self.assertEqual(posted["location"], {"directory": "/tmp"})
        self.assertEqual(posted["agent"], "build")
        self.assertEqual(posted["model"], {"id": "echo", "providerID": "stub"})
        self.assertEqual(posted["metadata"], {"ownerUserId": "u1"})
        self.assertEqual(client.session_owner("ses_new"), "u1")

        sessions = await client.list_sessions(user_id="u1", is_admin=False, search="Kit", archived=True)
        self.assertEqual(state["last_list_params"]["parentID"], "null")
        self.assertEqual(state["last_list_params"]["search"], "Kit")
        self.assertEqual(state["last_list_params"]["archived"], "true")
        # Only sessions owned by u1 are visible to a non-admin.
        self.assertEqual([s["sessionId"] for s in sessions], ["ses_new"])
        # Owner-less sessions are visible to admins; pinned sorts first.
        admin_sessions = await client.list_sessions(user_id="u1", is_admin=True)
        self.assertEqual([s["sessionId"] for s in admin_sessions], ["ses_other", "ses_new"])
        self.assertTrue(admin_sessions[0]["pinned"])

        # Pin sets metadata.pinned via PATCH; rename sets title.
        await client.pin_session("ses_new", True)
        patch_calls = transport.calls("PATCH", "/api/session/ses_new")
        self.assertEqual(patch_calls[-1][3], {"metadata": {"ownerUserId": "u1", "pinned": True}})
        renamed = await client.rename_session("ses_new", "  Kitchen   Lights ")
        self.assertEqual(state["sessions"]["ses_new"]["title"], "Kitchen Lights")
        self.assertEqual(transport.calls("PATCH", "/api/session/ses_new")[-1][3], {"title": "Kitchen Lights"})
        self.assertTrue(any(s["title"] == "Kitchen Lights" for s in renamed))

        forked = await client.fork_session(
            "ses_new", message_id="msg_a", title="Branch", user_id="u1", is_admin=False
        )
        self.assertEqual(state["last_fork_body"], {"before": "msg_a"})
        self.assertEqual(forked["sessionId"], "ses_fork")
        self.assertTrue(any(r[1] == "/api/session/ses_fork" and r[0] == "PATCH" for r in transport.requests))
        self.assertEqual(forked["snapshot"]["sessionId"], "ses_fork")
        self.assertEqual(state["sessions"]["ses_fork"]["metadata"]["ownerUserId"], "u1")

        remaining = await client.delete_session("ses_other", user_id="admin", is_admin=True)
        self.assertNotIn("ses_other", [s["sessionId"] for s in remaining])
        self.assertTrue(transport.calls("DELETE", "/api/session/ses_other"))

        with self.assertRaises(ValueError):
            await client.delete_session("../bad")
        with self.assertRaises(PermissionError):
            await client.load_session("ses_other", user_id="u1", is_admin=False)

    async def test_prompt_files_queue_remove_cancel_and_permissions(self) -> None:
        routes = base_routes()
        routes["_dir"] = "/tmp"
        add_session_routes(routes, "ses_p")
        replies = []

        def post_prompt(params, body):
            delivery = body.get("delivery") or "steer"
            msg_id = "msg_q" if delivery == "queue" else "msg_u"
            return {"data": {
                "id": msg_id, "sessionID": "ses_p", "type": "user",
                "time": {"created": 1797626444000},
                "payload": {"text": body.get("text") or "", **({"files": body["files"]} if body.get("files") else {})},
                "delivery": delivery,
            }}

        routes[("POST", "/api/session/ses_p/prompt")] = post_prompt
        replies.append(routes[("POST", "/api/session/ses_p/prompt")])
        routes[("DELETE", "/api/session/ses_p/inbox/msg_q")] = (204, None)
        routes[("POST", "/api/session/ses_p/interrupt")] = (200, {})
        routes[("POST", "/api/session/ses_p/permission/per_1/reply")] = (204, None)
        routes[("POST", "/api/session/ses_p/form/frm_1/reply")] = (204, None)
        transport = FakeTransport(routes)
        client = await self._start(transport)
        client.active_session_id = "ses_p"
        client._cache_session_info({"id": "ses_p", "title": "P", "metadata": {"ownerUserId": "u1"},
                                    "model": {"id": "echo", "providerID": "stub", "variant": "default"}})
        client._ensure_state("ses_p")

        # Non-running prompt: plain steer, attachment becomes data URI.
        res = await client.send_prompt(
            "hello",
            images=[{"name": "a.png", "mimeType": "image/png", "data": "aGVsbG8="}],
            session_id="ses_p",
        )
        self.assertFalse(res["queued"])
        body = transport.calls("POST", "/api/session/ses_p/prompt")[-1][3]
        self.assertEqual(body["text"], "hello")
        self.assertNotIn("delivery", body)
        self.assertEqual(body["files"], [{"uri": "data:image/png;base64,aGVsbG8=", "name": "a.png"}])

        # Running turn: prompt is sent with delivery=queue and appears in queue payload.
        client._running_sessions.add("ses_p")
        res2 = await client.send_prompt("follow up", session_id="ses_p")
        self.assertTrue(res2["queued"])
        self.assertEqual(res2["id"], "msg_q")
        self.assertEqual(res2["queuedPrompts"][0]["text"], "follow up")
        body2 = transport.calls("POST", "/api/session/ses_p/prompt")[-1][3]
        self.assertEqual(body2["delivery"], "queue")
        snap = client.snapshot(session_id="ses_p")
        self.assertEqual(len(snap["queuedPrompts"]), 1)
        self.assertEqual(snap["queuedPrompts"][0]["id"], "msg_q")

        remaining = await client.remove_queued_prompt(item_id="msg_q", session_id="ses_p")
        self.assertEqual(remaining, [])
        self.assertTrue(transport.calls("DELETE", "/api/session/ses_p/inbox/msg_q"))

        # Permission response sends decision; cancel_turn rejects pending permissions + interrupts.
        client._pending_permissions["per_1"] = client._permission_from_request({
            "id": "per_1", "sessionID": "ses_p", "action": "shell", "resources": ["echo hi"],
            "source": {"type": "tool", "messageID": "m", "id": "call_1"},
        })
        await client.cancel_turn(session_id="ses_p")
        perm_call = transport.calls("POST", "/api/session/ses_p/permission/per_1/reply")[-1][3]
        self.assertEqual(perm_call, {"decision": "reject"})
        self.assertTrue(transport.calls("POST", "/api/session/ses_p/interrupt"))
        self.assertEqual(client._pending_permissions, {})

        # Form reply maps to answer keyed by first field.
        client._pending_forms["frm_1"] = {
            "form_id": "frm_1", "session_id": "ses_p", "tool_call_id": "q1",
            "form": {"id": "frm_1", "sessionID": "ses_p", "title": "Q",
                     "fields": [{"key": "q0", "type": "string", "title": "Color"}]},
        }
        self.assertTrue(await client.respond_form("frm_1", "Red"))
        self.assertEqual(
            transport.calls("POST", "/api/session/ses_p/form/frm_1/reply")[-1][3],
            {"answer": {"q0": "Red"}},
        )

        # Multi-field non-q{i} form remaps positional keys and maps option labels to values.
        routes[("POST", "/api/session/ses_p/form/frm_2/reply")] = (204, None)
        client._pending_forms["frm_2"] = {
            "form_id": "frm_2", "session_id": "ses_p", "tool_call_id": "q2",
            "form": {
                "id": "frm_2",
                "sessionID": "ses_p",
                "title": "Setup",
                "fields": [
                    {
                        "key": "provider",
                        "type": "multiselect",
                        "title": "Providers",
                        "options": [
                            {"value": "exa", "label": "Exa Search"},
                            {"value": "tavily", "label": "Tavily"},
                        ],
                    },
                    {
                        "key": "note",
                        "type": "string",
                        "title": "Note",
                    },
                ],
            },
        }
        self.assertTrue(await client.respond_form("frm_2", {"q0": ["Exa Search", "tavily"], "q1": "custom"}))
        self.assertEqual(
            transport.calls("POST", "/api/session/ses_p/form/frm_2/reply")[-1][3],
            {"answer": {"provider": ["exa", "tavily"], "note": "custom"}},
        )

        # Forms whose real keys are q1/q0 in reverse order are not scrambled.
        routes[("POST", "/api/session/ses_p/form/frm_3/reply")] = (204, None)
        client._pending_forms["frm_3"] = {
            "form_id": "frm_3", "session_id": "ses_p", "tool_call_id": "q3",
            "form": {
                "id": "frm_3",
                "sessionID": "ses_p",
                "title": "Reversed",
                "fields": [
                    {"key": "q1", "type": "string", "title": "First"},
                    {"key": "q0", "type": "string", "title": "Second"},
                ],
            },
        }
        self.assertTrue(await client.respond_form("frm_3", {"q0": "two", "q1": "one"}))
        self.assertEqual(
            transport.calls("POST", "/api/session/ses_p/form/frm_3/reply")[-1][3],
            {"answer": {"q0": "two", "q1": "one"}},
        )

        # Oversized attachment is rejected locally before any HTTP call.
        with self.assertRaises(ValueError):
            await client.send_prompt(
                "big",
                attachments=[{"name": "big.bin", "mimeType": "image/png",
                              "data": "A" * (MAX_ATTACHMENT_BASE64_CHARS + 4)}],
                session_id="ses_p",
            )

    async def test_modes_models_and_btw(self) -> None:
        routes = base_routes()
        routes["_dir"] = "/tmp"
        add_session_routes(routes, "ses_m")
        routes[("POST", "/api/session/ses_m/agent")] = (204, None)
        routes[("POST", "/api/session/ses_m/model")] = (204, None)
        routes[("POST", "/api/session/ses_m/prompt")] = lambda _p, body: {
            "data": {"id": "msg_1", "sessionID": "ses_m", "type": "user",
                     "time": {"created": 1797626444000}, "payload": {"text": body["text"]},
                     "delivery": body.get("delivery") or "steer"}
        }
        gen_gate = asyncio.Event()

        async def generate(_params, _body):
            await gen_gate.wait()
            return {"data": {"text": "Side answer.", "tokens": {"input": 1, "output": 1, "reasoning": 0,
                                                                 "cache": {"read": 0, "write": 0}}, "cost": 0}}

        routes[("POST", "/api/session/ses_m/generate")] = generate
        routes[("POST", "/api/session/ses_m/fork")] = {
            "data": {"id": "ses_bfork", "title": "Side (fork)", "metadata": {"ownerUserId": ""},
                     "location": {"directory": "/tmp"},
                     "time": {"created": 1, "updated": 1}}
        }
        routes[("GET", "/api/session/ses_bfork")] = {
            "data": {"id": "ses_bfork", "title": "Side", "metadata": {},
                     "location": {"directory": "/tmp"}, "time": {"created": 1, "updated": 1}}
        }
        routes[("PATCH", "/api/session/ses_bfork")] = (204, None)
        routes[("POST", "/api/session/ses_bfork/prompt")] = lambda _p, body: {
            "data": {"id": "msg_2", "sessionID": "ses_bfork", "type": "user",
                     "time": {"created": 1797626445000}, "payload": {"text": body["text"]},
                     "delivery": body.get("delivery") or "steer"}
        }
        add_session_routes(routes, "ses_bfork")
        transport = FakeTransport(routes)
        client = await self._start(transport)
        client.active_session_id = "ses_m"
        client._cache_session_info({"id": "ses_m", "title": "M", "metadata": {},
                                    "model": {"id": "echo", "providerID": "stub", "variant": "default"}})
        client._ensure_state("ses_m")
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        unsub = client.subscribe(on_event)
        try:
            await client.set_mode("plan")
            self.assertEqual(transport.calls("POST", "/api/session/ses_m/agent")[-1][3], {"agent": "plan"})
            self.assertEqual(client.snapshot(session_id="ses_m")["modes"]["currentModeId"], "plan")
            mode_ev = next(e for e in events if e.get("type") == "mode_update")
            self.assertEqual(mode_ev["currentModeId"], "plan")

            await client.set_config_option("model", "stub/tool#high")
            self.assertEqual(
                transport.calls("POST", "/api/session/ses_m/model")[-1][3],
                {"model": {"id": "tool", "providerID": "stub", "variant": "high"}},
            )
            cfg_ev = next(e for e in events if e.get("type") == "config_update")
            model_opt = next(o for o in cfg_ev["configOptions"] if o["id"] == "model")
            self.assertEqual(model_opt["currentValue"], "stub/tool")
            self.assertEqual(
                [m["id"] for m in cfg_ev["models"]], ["stub/echo", "stub/tool"]
            )

            await client.set_config_option("thought_level", "low")
            self.assertEqual(
                transport.calls("POST", "/api/session/ses_m/model")[-1][3],
                {"model": {"id": "tool", "providerID": "stub", "variant": "low"}},
            )

            # /btw runs generate without adding a user turn.
            started = await client.start_btw("What is X?", session_id="ses_m")
            btw_id = started["btwId"]
            self.assertTrue(any(e.get("type") == "btw_start" for e in events))
            gen_gate.set()
            for _ in range(50):
                if not client._btw_tasks:
                    break
                await asyncio.sleep(0.01)
            end_ev = next(e for e in events if e.get("type") == "btw_end")
            self.assertEqual(end_ev["item"]["status"], "done")
            self.assertEqual(end_ev["item"]["answer"], "Side answer.")
            self.assertTrue(any(e.get("type") == "btw_chunk" for e in events))

            promoted = await client.promote_btw(btw_id)
            self.assertEqual(promoted["sessionId"], "ses_bfork")
            prompt_body = transport.calls("POST", "/api/session/ses_bfork/prompt")[-1][3]
            self.assertEqual(prompt_body["text"], "What is X?")
            self.assertEqual(promoted["snapshot"]["sessionId"], "ses_bfork")
        finally:
            unsub()

        # Cancelling a running /btw marks it cancelled without touching the main session.
        gen_gate.clear()
        client.active_session_id = "ses_m"
        started2 = await client.start_btw("Slow side question", session_id="ses_m")
        self.assertTrue(await client.cancel_btw(started2["btwId"]))
        for _ in range(50):
            if not client._btw_tasks:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(client._find_btw(started2["btwId"]).status, "cancelled")
        self.assertFalse(transport.calls("POST", "/api/session/ses_m/interrupt"))

    async def test_chat_rules_and_set_session_permissions(self) -> None:
        routes = base_routes()
        routes["_dir"] = "/tmp"
        add_session_routes(routes, "ses_cr")
        routes[("GET", "/api/session/ses_cr")]["data"]["permissions"] = [
            {"action": "edit", "resource": "*", "effect": "deny"},
            {"action": "shell", "resource": "*", "effect": "allow"},
            {"action": "ha_api", "resource": "*", "effect": "ask"},
            {"action": "edit", "resource": "foo", "effect": "allow"},
        ]
        routes[("PATCH", "/api/session/ses_cr")] = (204, None)
        transport = FakeTransport(routes)
        client = await self._start(transport)

        self.assertEqual(client._chat_rules([]), {"edits": None, "shell": None})
        self.assertEqual(
            client._chat_rules([
                {"action": "edit", "resource": "*", "effect": "deny"},
                {"action": "edit", "resource": "*", "effect": "allow"},
                {"action": "shell", "resource": "*", "effect": "ask"},
                {"action": "edit", "resource": "other", "effect": "deny"},
                {"action": "ha_api", "resource": "*", "effect": "allow"},
            ]),
            {"edits": "allow", "shell": "ask"},
        )

        client.active_session_id = "ses_cr"
        snap = await client.load_session("ses_cr")
        self.assertEqual(snap["chatRules"], {"edits": "deny", "shell": "allow"})
        self.assertEqual(
            client.snapshot(session_id="ses_cr", user_id="u1", is_admin=True)["chatRules"],
            {"edits": "deny", "shell": "allow"},
        )

        with self.assertRaises(ValueError):
            await client.set_session_permissions("ses_cr", "always", None)
        with self.assertRaises(ValueError):
            await client.set_session_permissions("ses_cr", None, "never")
        self.assertFalse(transport.calls("PATCH", "/api/session/ses_cr"))

        rules = await client.set_session_permissions("ses_cr", "allow", "deny")
        self.assertEqual(rules, {"edits": "allow", "shell": "deny"})
        body = transport.calls("PATCH", "/api/session/ses_cr")[-1][3]
        self.assertEqual(
            body,
            {"permissions": [
                {"action": "ha_api", "resource": "*", "effect": "ask"},
                {"action": "edit", "resource": "foo", "effect": "allow"},
                {"action": "edit", "resource": "*", "effect": "allow"},
                {"action": "shell", "resource": "*", "effect": "deny"},
            ]},
        )
        self.assertEqual(
            client.snapshot(session_id="ses_cr")["chatRules"],
            {"edits": "allow", "shell": "deny"},
        )

        rules = await client.set_session_permissions("ses_cr", None, None)
        self.assertEqual(rules, {"edits": None, "shell": None})
        body = transport.calls("PATCH", "/api/session/ses_cr")[-1][3]
        self.assertEqual(
            body,
            {"permissions": [
                {"action": "ha_api", "resource": "*", "effect": "ask"},
                {"action": "edit", "resource": "foo", "effect": "allow"},
            ]},
        )
        self.assertEqual(
            client.snapshot(session_id="ses_cr", user_id="u1", is_admin=True)["chatRules"],
            {"edits": None, "shell": None},
        )

    async def test_cli_info_commands_and_session_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sub").mkdir()
            (root / "notes.md").write_text("# Notes\nhello\n", encoding="utf-8")
            (root / "sub" / "data.yaml").write_text("a: 1\n", encoding="utf-8")
            (root / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
            outside = root.parent / f"{root.name}-outside.md"
            outside.write_text("secret", encoding="utf-8")
            self.addCleanup(lambda: outside.exists() and outside.unlink())
            os.symlink(outside, root / "link.md")

            routes = base_routes(str(root))
            routes["_dir"] = str(root)
            messages = [
                {
                    "id": "msg_2", "type": "assistant", "time": {"created": 2000},
                    "agent": "build", "model": {"id": "echo", "providerID": "stub"},
                    "content": [
                        {"type": "text", "text": "Edited notes"},
                        {"type": "tool", "id": "call_edit", "name": "edit",
                         "state": {"status": "completed", "input": {"filePath": "notes.md"},
                                   "content": [{"type": "text", "text": "ok"}]},
                         "time": {"created": 2000}},
                    ],
                },
                {"id": "msg_1", "type": "user", "time": {"created": 1000}, "text": "Edit"},
            ]
            add_session_routes(
                routes, "ses_files", messages=messages,
                diff=[{"file": "sub/data.yaml", "patch": "+a: 1", "additions": 1,
                       "deletions": 0, "status": "added"}],
            )
            transport = FakeTransport(routes)
            client = await self._start(transport)
            snap = await client.load_session("ses_files", title="Files")
            self.assertEqual(snap["sessionId"], "ses_files")
            arts = client.list_artifacts(session_id="ses_files")
            names = [a["name"] for a in arts["artifacts"]]
            self.assertIn("notes.md", names)
            self.assertIn("sub/data.yaml", names)
            self.assertNotIn("link.md", names)
            read = client.read_artifact("notes.md", session_id="ses_files")
            self.assertEqual(read["kind"], "markdown")
            self.assertIn("# Notes", read["content"])
            img_path, img_mime = client.resolve_artifact_image("ses_files", "pic.png")
            self.assertEqual(img_mime, "image/png")
            self.assertEqual(img_path, (root / "pic.png").resolve())
            dl_path, dl_name, dl_mime = client.resolve_artifact_download("ses_files", "notes.md")
            self.assertEqual(dl_name, "notes.md")
            self.assertEqual(dl_mime, "application/octet-stream")
            for bad in ("../outside.md", "sub/../../outside.md", "link.md"):
                with self.assertRaises((ValueError, FileNotFoundError)):
                    client.read_artifact(bad, session_id="ses_files")
            with self.assertRaises((ValueError, FileNotFoundError)):
                client.resolve_artifact_image("ses_files", "link.md")

            # CLI-style info commands over REST
            for cmd in ("mcp", "plugins", "skills", "commands", "models", "agents", "providers", "debug", "stats", "status", "usage", "changelog"):
                res = await client.run_cli_info(cmd, session_id="ses_files")
                self.assertEqual(res["command"], cmd)
                self.assertIn("text", res)
            mcp = await client.run_cli_info("mcp")
            self.assertIn("home-assistant", mcp["text"])
            usage = await client.run_cli_info("usage", session_id="ses_files")
            self.assertEqual(usage["data"]["source"], "opencode")
            self.assertEqual(usage["data"]["session"]["context_size"], 2000)
            self.assertEqual(usage["data"]["session"]["providerID"], "stub")
            groups = usage["data"]["groups"]
            self.assertEqual(groups[0]["name"], "OpenCode Go")
            self.assertAlmostEqual(groups[1]["buckets"][0]["remaining_fraction"], 0.75)
            by_id = {p["id"]: p for p in usage["data"]["providers"]}
            self.assertEqual(by_id["opencode-go"]["groups"][0]["name"], "OpenCode Go")
            self.assertEqual(by_id["stub"]["name"], "Stub Provider")
            self.assertEqual(by_id["stub"]["models"][0]["id"], "echo")
            self.assertEqual(by_id["stub"]["totals"]["steps"], 3)
            self.assertEqual(by_id["stub"]["totals"]["input"], 100)
            self.assertAlmostEqual(by_id["stub"]["totals"]["cost"], 0.25)
            self.assertEqual(by_id["anthropic"]["models"][0]["id"], "claude")
            self.assertEqual(usage["data"]["opencode"]["version"], "2.6.4")
            with self.assertRaises(ValueError):
                await client.run_cli_info("bogus")

            # Diff helper registers files and maps assistant message to the preceding user message.
            diffs = await client.get_session_diff("ses_files", "msg_2")
            self.assertEqual(diffs[0]["file"], "sub/data.yaml")
            diff_call = transport.calls("GET", "/api/session/ses_files/diff")[-1]
            self.assertEqual(diff_call[2].get("from"), "msg_1")

    async def test_automation_methods(self) -> None:
        aut = {
            "id": "aut_1",
            "name": "Morning summary",
            "projectID": "p",
            "directory": "/tmp",
            "sessionID": "ses_1",
            "trigger": {"type": "cron", "cron": "0 9 * * *"},
            "tz": "UTC",
            "action": {"type": "prompt", "prompt": "Summarize", "to": {"session": "ses_1"}},
            "status": "active",
            "runCount": 2,
            "time": {"created": 1, "updated": 2},
            "nextDueAt": 1000,
            "lastRunAt": 500,
            "lastOutcome": "fired",
        }
        payload = {
            "name": "Morning summary",
            "trigger": {"type": "cron", "cron": "0 9 * * *"},
            "action": {"type": "prompt", "prompt": "Summarize", "to": {"session": "ses_1"}},
            "sessionID": "ses_1",
        }
        routes = base_routes()
        routes[("GET", "/api/experimental/automation")] = {"data": [aut]}
        routes[("POST", "/api/experimental/automation")] = lambda _p, body: {"data": {**aut, "name": body["name"]}}
        routes[("PATCH", "/api/experimental/automation/aut_1")] = lambda _p, body: {"data": {**aut, **body}}
        routes[("DELETE", "/api/experimental/automation/aut_1")] = (204, None)
        routes[("POST", "/api/experimental/automation/aut_1/pause")] = {"data": {**aut, "status": "paused"}}
        routes[("POST", "/api/experimental/automation/aut_1/resume")] = {"data": {**aut, "status": "active"}}
        transport = FakeTransport(routes)
        client = await self._start(transport)

        listed = await client.list_automations()
        self.assertEqual([a["id"] for a in listed], ["aut_1"])
        created = await client.create_automation(payload)
        self.assertEqual(created["id"], "aut_1")
        self.assertEqual(transport.calls("POST", "/api/experimental/automation")[-1][3], payload)
        updated = await client.update_automation("aut_1", {"name": "Renamed"})
        self.assertEqual(updated["name"], "Renamed")
        self.assertEqual(
            transport.calls("PATCH", "/api/experimental/automation/aut_1")[-1][3],
            {"name": "Renamed"},
        )
        paused = await client.pause_automation("aut_1")
        self.assertEqual(paused["status"], "paused")
        resumed = await client.resume_automation("aut_1")
        self.assertEqual(resumed["status"], "active")
        await client.delete_automation("aut_1")
        self.assertEqual(len(transport.calls("DELETE", "/api/experimental/automation/aut_1")), 1)

        transport.routes[("GET", "/api/experimental/automation")] = (500, {"message": "boom"})
        with self.assertRaisesRegex(RuntimeError, "boom"):
            await client.list_automations()
        with self.assertRaises(ValueError):
            await client.update_automation("", {"name": "x"})

    async def test_usage_direct_go_fallback_and_helpers(self) -> None:
        meters = oc_client_mod._go_meters_from_response({
            "usage": {
                "rolling": {"status": "ok", "percent": 12, "resetsAt": "2026-12-20T00:00:00Z"},
                "weekly": {"status": "rate-limited", "percent": 100, "resetsAt": 1797700000000},
                "monthly": {"status": "ok", "percent": 0},
            }
        })
        self.assertEqual(meters["rolling"]["percent"], 12.0)
        self.assertFalse(meters["rolling"]["limited"])
        self.assertGreater(meters["rolling"]["resetsAt"], 1700000000000)
        self.assertTrue(meters["weekly"]["limited"])
        self.assertEqual(meters["weekly"]["resetsAt"], 1797700000000)
        self.assertNotIn("resetsAt", meters["monthly"])

        tmp = Path(tempfile.mkdtemp(prefix="oc-go-creds-"))
        data_dir = tmp / ".local" / "share" / "opencode"
        data_dir.mkdir(parents=True)
        db = data_dir / "opencode.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE credential (integration_id text, value text, active integer, time_updated integer)")
        con.execute("INSERT INTO credential VALUES ('opencode-go', ?, 1, 10)", (json.dumps({"type": "key", "key": "sk-go"}),))
        con.execute("INSERT INTO credential VALUES ('opencode', ?, 1, 20)", (json.dumps({"type": "oauth", "access": "acc-1", "metadata": {"orgID": "org_1"}}),))
        con.execute("INSERT INTO credential VALUES ('opencode-go', ?, 0, 30)", (json.dumps({"type": "key", "key": "sk-old"}),))
        con.commit()
        con.close()
        env = {
            "HOME": str(tmp),
            "XDG_DATA_HOME": str(tmp / ".local/share"),
            "OPENCODE_CONFIG_DIR": str(tmp / "cfg"),
            "XDG_CONFIG_HOME": str(tmp / "xdg"),
        }
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("OPENCODE_API_KEY", None)
            os.environ.pop("OPENCODE_DB", None)
            tokens = oc_client_mod._opencode_go_tokens()
        self.assertIn({"token": "sk-go", "orgID": ""}, tokens)
        self.assertIn({"token": "acc-1", "orgID": "org_1"}, tokens)
        self.assertNotIn("sk-old", [t["token"] for t in tokens])

    async def test_usage_command_uses_direct_go_usage_when_limits_missing(self) -> None:
        routes = base_routes()
        routes["_dir"] = "/tmp"
        routes[("GET", "/api/experimental/usage/limits")] = {"location": {"directory": "/tmp"}, "data": None}
        client = await self._start(FakeTransport(routes))
        direct = {
            "rolling": {"percent": 10, "limited": False, "resetsAt": 1797626444000},
            "weekly": {"percent": 40, "limited": False, "resetsAt": 1797626444000},
            "monthly": {"percent": 90, "limited": False, "resetsAt": 1797626444000},
        }
        with mock.patch.object(OCClient, "_direct_go_usage", new=mock.AsyncMock(return_value=direct)):
            usage = await client.run_cli_info("usage")
        groups = usage["data"]["groups"]
        self.assertEqual(groups[0]["name"], "OpenCode Go")
        self.assertEqual([b["name"] for b in groups[0]["buckets"]], ["Rolling", "Weekly", "Monthly"])
        self.assertAlmostEqual(groups[0]["buckets"][0]["remaining_fraction"], 0.9)
        by_id = {p["id"]: p for p in usage["data"]["providers"]}
        self.assertEqual(by_id["opencode-go"]["groups"][0]["name"], "OpenCode Go")


    async def test_admin_new_session_uses_default_model(self) -> None:
        routes = base_routes()
        routes["_dir"] = "/tmp"
        posted: list[dict] = []

        def post_session(_params, body):
            posted.append(body)
            return {
                "data": {
                    "id": "ses_def",
                    "projectID": "p",
                    "title": "New Chat",
                    "time": {"created": 1, "updated": 1},
                    "location": {"directory": "/tmp"},
                    "model": body.get("model"),
                    "metadata": body.get("metadata") or {},
                }
            }

        routes[("POST", "/api/session")] = post_session
        routes[("GET", "/api/session/ses_def")] = {"data": {
            "id": "ses_def", "projectID": "p", "title": "New Chat",
            "time": {"created": 1, "updated": 1}, "location": {"directory": "/tmp"},
            "metadata": {},
        }}
        client = await self._start(FakeTransport(routes))
        snap = await client.new_session()
        self.assertEqual(posted[-1]["model"], {"id": "echo", "providerID": "stub"})
        model_opt = next(o for o in snap["configOptions"] if o["id"] == "model")
        self.assertEqual(model_opt["currentValue"], "stub/echo")


if __name__ == "__main__":
    unittest.main()
