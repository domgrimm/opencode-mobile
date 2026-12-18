"""Unit & live integration tests for ACPClient."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "antigravity-mobile" / "app"
sys.path.insert(0, str(APP_DIR))

from acp_client import ACPClient, parse_acp_usage_markdown  # noqa: E402

FAKE_ACP_SERVER = r"""
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")

    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "Fake ACP", "version": "0.1.0"},
                "agentCapabilities": {"loadSession": True},
            },
        })
    elif method == "session/new":
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": "sess-1",
                "modes": {
                    "currentModeId": "default",
                    "availableModes": [
                        {"id": "default", "name": "Default"},
                        {"id": "plan", "name": "Plan"},
                    ],
                },
                "configOptions": [
                    {
                        "id": "model",
                        "name": "Model",
                        "currentValue": "gemini-4-neon",
                        "options": [{"value": "gemini-4-neon", "name": "Gemini 4 Neon"}],
                    },
                    {
                        "id": "thought_level",
                        "name": "Thinking Level",
                        "currentValue": "high",
                        "options": [{"value": "low", "name": "Low"}, {"value": "high", "name": "High"}],
                    },
                ],
            },
        })
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "sess-1",
                "update": {
                    "sessionUpdate": "available_commands_update",
                    "availableCommands": [{"name": "compact", "description": "Compact context"}],
                },
            },
        })
    elif method == "session/list":
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessions": [{"sessionId": "sess-1", "title": "Kitchen Lights", "updatedAt": "2026-12-12T06:00:00Z"}]
            },
        })
    elif method == "session/set_mode":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method == "session/set_config_option":
        val = msg["params"]["value"]
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "configOptions": [
                    {"id": "thought_level", "name": "Thinking Level", "currentValue": val, "options": [{"value": "low", "name": "Low"}, {"value": "high", "name": "High"}]}
                ]
            },
        })
    elif method == "session/prompt":
        sid = msg["params"]["sessionId"]
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "Checking state..."}}}})
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "name": "run_command", "args": {"CommandLine": "ha-api states --compact"}, "status": "in_progress"}}})
        # Ask permission from client
        send({
            "jsonrpc": "2.0",
            "id": "perm-99",
            "method": "session/request_permission",
            "params": {
                "sessionId": sid,
                "toolCall": {"toolCallId": "tc-1", "name": "run_command", "title": "Run ha-api"},
                "options": [
                    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
                ],
            },
        })
        # Wait for client's permission response
        perm_line = sys.stdin.readline()
        perm_resp = json.loads(perm_line)
        chosen = perm_resp.get("result", {}).get("outcome", {}).get("optionId", "cancelled")
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed", "rawOutput": "light.kitchen on"}}})
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Approved via {chosen}: Kitchen light is on."}}}})
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
"""


class TestACPClientMock(unittest.IsolatedAsyncioTestCase):
    async def test_full_prompt_and_permission_flow(self) -> None:
        client = ACPClient(
            cwd="/tmp",
            command=[sys.executable, "-u", "-c", FAKE_ACP_SERVER],
        )
        events: list[dict] = []
        perm_ready = asyncio.Event()
        turn_done = asyncio.Event()

        async def on_event(ev: dict) -> None:
            events.append(ev)
            if ev.get("type") == "permission_request":
                perm_ready.set()
            elif ev.get("type") == "turn_end":
                turn_done.set()

        unsub = client.subscribe(on_event)
        try:
            await client.start()
            self.assertTrue(client.connected)
            self.assertEqual(client.agent_info.get("name"), "Fake ACP")

            snap = await client.new_session()
            self.assertEqual(snap["sessionId"], "sess-1")

            sessions = await client.list_sessions()
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["title"], "Kitchen Lights")

            await client.set_mode("plan")
            self.assertEqual(client.modes["currentModeId"], "plan")

            await client.set_config_option("thought_level", "low")
            self.assertEqual(client.config_options[0]["currentValue"], "low")

            await client.send_prompt("Is the kitchen light on?")
            await asyncio.wait_for(perm_ready.wait(), timeout=5.0)

            # Verify pending permission is included in reconnect snapshot
            mid_snap = client.snapshot()
            self.assertEqual(len(mid_snap["pendingPermissions"]), 1)
            req_id = mid_snap["pendingPermissions"][0]["requestId"]

            ok = await client.respond_permission(req_id, option_id="allow_once")
            self.assertTrue(ok)

            await asyncio.wait_for(turn_done.wait(), timeout=5.0)

            final_snap = client.snapshot()
            self.assertFalse(final_snap["isRunning"])
            self.assertEqual(final_snap["pendingPermissions"], [])
            roles = [item["type"] for item in final_snap["timeline"]]
            self.assertEqual(roles, ["user", "thought", "tool_call", "assistant"])
            self.assertIn("Approved via allow_once", final_snap["timeline"][-1]["text"])
            self.assertEqual(final_snap["timeline"][2]["status"], "completed")
        finally:
            unsub()
            await client.stop()

    async def test_delete_session_flows(self) -> None:
        import tempfile

        fake_server = r"""
import json, os, sys
from pathlib import Path

state_file = Path(os.environ["FAKE_STATE_FILE"])
counter = 0

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    data = json.loads(state_file.read_text(encoding="utf-8"))

    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "Fake ACP", "version": "0.1.0"},
                "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"close": {}, "list": {}, "load": {}}},
            },
        })
    elif method == "session/new":
        counter += 1
        sid = f"sess-new-{counter}"
        data["sessions"].insert(0, {"sessionId": sid, "title": "New Chat", "updatedAt": "2026-12-12T06:05:00Z"})
        state_file.write_text(json.dumps(data), encoding="utf-8")
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid, "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}]}}})
    elif method == "session/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessions": data["sessions"]}})
    elif method == "session/close":
        data["closed"].append(msg["params"]["sessionId"])
        state_file.write_text(json.dumps(data), encoding="utf-8")
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
"""
        fake_clean = r"""
import json, os, sys
from pathlib import Path

sid = sys.argv[1]
state_file = Path(os.environ["FAKE_STATE_FILE"])
data = json.loads(state_file.read_text(encoding="utf-8"))
data["cleaned"].append(sid)
data["sessions"] = [s for s in data["sessions"] if s["sessionId"] != sid]
state_file.write_text(json.dumps(data), encoding="utf-8")
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "sessions": [
                            {"sessionId": "sess-old-2", "title": "Old Chat", "updatedAt": "2026-12-12T05:00:00Z"}
                        ],
                        "closed": [],
                        "cleaned": [],
                    }
                ),
                encoding="utf-8",
            )
            env = {"FAKE_STATE_FILE": str(state_path)}
            client = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_server],
                clean_command=[sys.executable, "-c", fake_clean],
                env=env,
            )
            try:
                await client.start()
                snap = await client.new_session()
                active_id = snap["sessionId"]
                self.assertEqual(active_id, "sess-new-1")

                # Reject invalid / flag-like session IDs
                for bad_id in ("", "--older-than", "../etc/passwd", "bad id"):
                    with self.assertRaises(ValueError):
                        await client.delete_session(bad_id)

                # Delete inactive session
                remaining = await client.delete_session("sess-old-2")
                self.assertEqual([s["sessionId"] for s in remaining], ["sess-new-1"])
                self.assertEqual(client.active_session_id, "sess-new-1")

                # Delete active session -> closes old session and opens a fresh one
                await client.delete_session("sess-new-1")
                self.assertEqual(client.active_session_id, "sess-new-2")
                state_data = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertEqual(state_data["closed"], ["sess-new-1"])
                self.assertEqual(state_data["cleaned"], ["sess-old-2", "sess-new-1"])
            finally:
                await client.stop()

    async def test_large_session_load_compaction_and_pagination(self) -> None:
        fake_huge_server = r"""
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "Fake Huge ACP", "version": "0.1.0"},
                "agentCapabilities": {"loadSession": True},
            },
        })
    elif method == "session/load":
        sid = msg["params"]["sessionId"]
        big_chunk = "X" * 100000  # 100 KB per tool output
        for i in range(150):
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": f"Turn {i}"}}}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "tool_call", "toolCallId": f"tc-{i}", "name": "run_command", "status": "completed", "rawOutput": big_chunk}}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Reply {i}"}}}})
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid}})
"""
        client = ACPClient(
            cwd="/tmp",
            command=[sys.executable, "-u", "-c", fake_huge_server],
        )
        try:
            await client.start()
            snap = await client.load_session("huge-sess-1", title="Huge Migrated Chat")
            encoded = json.dumps({"type": "state_sync", "state": snap}).encode("utf-8")
            # Must stay safely below HA Ingress ~4 MiB WS frame limit
            self.assertLess(len(encoded), 1_200_000)
            self.assertGreater(snap["timelineOffset"], 0)
            self.assertEqual(snap["timelineTotal"], 450)
            self.assertEqual(snap["timeline"][-1]["text"], "Reply 149")

            # Verify oversized tool outputs were compacted
            tool_items = [it for it in snap["timeline"] if it["type"] == "tool_call"]
            self.assertTrue(tool_items)
            self.assertIn("truncated", tool_items[-1]["rawOutput"])
            self.assertLess(len(tool_items[-1]["rawOutput"]), 9_000)

            # Verify pagination walks cleanly all the way back to offset 0
            offset = snap["timelineOffset"]
            loaded = list(snap["timeline"])
            while offset > 0:
                page = client.get_older_history(offset)
                self.assertTrue(page["items"])
                self.assertLess(page["timelineOffset"], offset)
                loaded = page["items"] + loaded
                offset = page["timelineOffset"]
            self.assertEqual(len(loaded), snap["timelineTotal"])
            self.assertEqual(loaded[0]["text"], "Turn 0")
        finally:
            await client.stop()

    async def test_update_steps_converts_to_in_place_plan_cards(self) -> None:
        client = ACPClient(cwd="/tmp")
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        unsub = client.subscribe(on_event)
        try:
            # Turn 1: user message + two update_steps tool calls + completion updates
            client._append_text_item("user", "Build feature A")
            await client._handle_session_update(
                {
                    "sessionId": "s1",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-steps-1",
                        "name": "update_steps",
                        "args": {
                            "steps": [
                                {"title": "Inspect code", "status": "in_progress"},
                                {"title": "Write tests", "status": "pending"},
                            ]
                        },
                    },
                }
            )
            await client._handle_session_update(
                {
                    "sessionId": "s1",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "tc-steps-1",
                        "status": "completed",
                        "rawOutput": "OK",
                    },
                }
            )
            await client._handle_session_update(
                {
                    "sessionId": "s1",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-steps-2",
                        "name": "update_steps",
                        "args": {
                            "steps": [
                                {"title": "Inspect code", "status": "done"},
                                {"title": "Write tests", "status": "done"},
                            ]
                        },
                    },
                }
            )

            # Should have NO generic tool_call items and ONE updated plan card
            self.assertEqual([it["type"] for it in client.timeline], ["user", "plan"])
            self.assertEqual(
                client.timeline[1]["entries"],
                [
                    {"content": "Inspect code", "status": "completed"},
                    {"content": "Write tests", "status": "completed"},
                ],
            )
            self.assertEqual([e["type"] for e in events], ["plan_update", "plan_update"])

            # Turn 2: new user message starts a new checklist card without clobbering Turn 1
            client._append_text_item("user", "Build feature B")
            await client._handle_session_update(
                {
                    "sessionId": "s1",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-steps-3",
                        "name": "update_steps",
                        "args": {"steps": [{"title": "Ship B", "status": "in_progress"}]},
                    },
                }
            )
            self.assertEqual([it["type"] for it in client.timeline], ["user", "plan", "user", "plan"])
            self.assertEqual(len(client.timeline[1]["entries"]), 2)
            self.assertEqual(client.timeline[3]["entries"], [{"content": "Ship B", "status": "in_progress"}])
        finally:
            unsub()

    async def test_run_cli_info_usage_and_allowlist(self) -> None:
        fake_cli = r"""
import json, sys
if sys.argv[1:3] == ["usage", "--json"]:
    print(json.dumps({
        "status": "SUCCESS",
        "response": "Gemini Models\tWeekly\t75%",
        "command": {
            "name": "usage",
            "data": {
                "groups": [{"name": "Gemini Models", "buckets": [{"name": "Weekly", "remaining_fraction": 0.75}]}]
            }
        }
    }))
else:
    print("ok", " ".join(sys.argv[1:]))
"""
        client = ACPClient(cwd="/tmp")
        res = await client.run_cli_info("usage", cli_prefix=[sys.executable, "-c", fake_cli])
        self.assertEqual(res["command"], "usage")
        self.assertEqual(res["data"]["groups"][0]["name"], "Gemini Models")
        self.assertIn("75%", res["text"])

        with self.assertRaises(ValueError):
            await client.run_cli_info("rm -rf /", cli_prefix=[sys.executable, "-c", fake_cli])

    async def test_switching_sessions_does_not_cancel_running_turn(self) -> None:
        fake_concurrent_server = r"""
import json, sys, threading, time

lock = threading.Lock()
cancelled = []
loaded_ids = []

def send(obj):
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

def run_slow_prompt(mid, sid):
    time.sleep(0.15)
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Part 1..."}}}})
    time.sleep(0.25)
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": " Background done"}}}})
    send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "Fake", "version": "0.1"}, "agentCapabilities": {"loadSession": True}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-a"}})
    elif method == "session/load":
        sid = msg["params"]["sessionId"]
        loaded_ids.append(sid)
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid}})
    elif method == "session/prompt":
        sid = msg["params"]["sessionId"]
        threading.Thread(target=run_slow_prompt, args=(mid, sid), daemon=True).start()
    elif method == "session/cancel":
        cancelled.append(msg["params"]["sessionId"])
    elif method == "session/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessions": [{"sessionId": "sess-a", "title": "A"}, {"sessionId": "sess-b", "title": "B"}], "cancelled": cancelled, "loaded": loaded_ids}})
"""
        client = ACPClient(cwd="/tmp", command=[sys.executable, "-u", "-c", fake_concurrent_server])
        try:
            await client.start()
            await client.new_session()
            self.assertEqual(client.active_session_id, "sess-a")

            # Start a slow turn on sess-a
            await client.send_prompt("Do long task")
            self.assertTrue(client.is_running)

            # Switch to sess-b while sess-a is still running
            snap_b = await client.load_session("sess-b", title="B")
            self.assertEqual(snap_b["sessionId"], "sess-b")
            self.assertFalse(snap_b["isRunning"])
            self.assertIn("sess-a", snap_b["runningSessionIds"])

            # Let Part 1 stream into sess-a while we are viewing sess-b
            await asyncio.sleep(0.22)
            self.assertEqual(client.timeline, [])  # did not bleed into sess-b

            # Switch BACK to sess-a while it is STILL running -> must NOT call session/load on ACP!
            snap_a = await client.load_session("sess-a", title="A")
            self.assertEqual(snap_a["sessionId"], "sess-a")
            self.assertTrue(snap_a["isRunning"])
            self.assertTrue(any("Part 1..." in str(it.get("text", "")) for it in snap_a["timeline"]))

            # Wait for sess-a's background task to finish cleanly
            task_a = client._running_tasks.get("sess-a")
            if task_a:
                await asyncio.wait_for(task_a, timeout=3.0)
            self.assertNotIn("sess-a", client._running_tasks)
            self.assertTrue(any("Background done" in str(it.get("text", "")) for it in client.timeline))

            # Confirm session/cancel was NEVER sent and session/load was ONLY called once (for cold sess-b)
            res = await client._request("session/list", {"cwd": "/tmp"}, timeout=5.0)
            self.assertEqual(res.get("cancelled"), [])
            self.assertEqual(res.get("loaded"), ["sess-b"])
        finally:
            await client.stop()

    async def test_background_waiting_and_unread_session_statuses(self) -> None:
        client = ACPClient(cwd="/tmp")
        client.active_session_id = "sess-b"
        await client._handle_permission_request(
            "rpc-1",
            {
                "sessionId": "sess-a",
                "toolCall": {"toolCallId": "tc-1", "name": "run_command"},
                "options": [{"optionId": "allow_once", "name": "Allow"}],
            },
        )
        snap = client.snapshot()
        self.assertEqual(snap["waitingSessionIds"], ["sess-a"])
        # Active session B should NOT see session A's permission card
        self.assertEqual(snap["pendingPermissions"], [])

        # Mark sess-a unread (as happens when background turn finishes while viewing sess-b)
        client._unread_sessions.add("sess-a")
        self.assertIn("sess-a", client.snapshot()["unreadSessionIds"])

        # Switching to sess-a clears unread and reveals sess-a's pending permission card
        client._session_states["sess-a"] = client._default_state
        client.connected = True
        client._proc = type("FakeProc", (), {"returncode": None})()
        snap_a = await client.load_session("sess-a", title="A")
        self.assertNotIn("sess-a", snap_a["unreadSessionIds"])
        self.assertEqual(len(snap_a["pendingPermissions"]), 1)

        # Verify ask_question tool_call marks session as waiting for input until user replies
        client._pending_permissions.clear()
        await client._handle_session_update(
            {
                "sessionId": "sess-a",
                "update": {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-ask-1",
                    "name": "ask_question",
                    "status": "completed",
                    "args": {"questions": [{"question": "Pick one", "options": ["A", "B"]}]},
                },
            }
        )
        self.assertIn("sess-a", client.snapshot()["waitingSessionIds"])

        # Subsequent user message clears waiting state
        await client._handle_session_update(
            {
                "sessionId": "sess-a",
                "update": {
                    "sessionUpdate": "user_message_chunk",
                    "content": {"type": "text", "text": "A"},
                },
            }
        )
        self.assertNotIn("sess-a", client.snapshot()["waitingSessionIds"])

        # Trailing tool_call_update for the ALREADY-answered ask_question must NOT re-trigger waiting
        await client._handle_session_update(
            {
                "sessionId": "sess-a",
                "update": {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "tc-ask-1",
                    "name": "ask_question",
                    "status": "completed",
                },
            }
        )
        self.assertNotIn("sess-a", client.snapshot()["waitingSessionIds"])

    async def test_pin_and_rename_sessions_persist_and_sort(self) -> None:
        import tempfile

        fake_server = r"""
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "Fake", "version": "0.1"}, "agentCapabilities": {"loadSession": True}}})
    elif method == "session/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessions": [
            {"sessionId": "sess-1", "title": "Newest Chat", "updatedAt": "2026-12-12T10:00:00Z"},
            {"sessionId": "sess-2", "title": "Older Chat", "updatedAt": "2026-12-12T08:00:00Z"},
        ]}})
    elif method == "session/load":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": msg["params"]["sessionId"]}})
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            meta_file = Path(tmpdir) / "session_meta.json"
            client = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_server],
                meta_path=meta_file,
            )
            try:
                await client.start()
                await client.load_session("sess-2", title="Older Chat")

                # Pin sess-2 -> moves to top
                sessions = await client.pin_session("sess-2", True)
                self.assertEqual([s["sessionId"] for s in sessions], ["sess-2", "sess-1"])
                self.assertTrue(sessions[0]["pinned"])
                self.assertFalse(sessions[1]["pinned"])

                # Rename sess-2 -> updates list AND active session_title
                sessions = await client.rename_session("sess-2", "My Pinned HA Project")
                self.assertEqual(sessions[0]["title"], "My Pinned HA Project")
                self.assertEqual(client.session_title, "My Pinned HA Project")
            finally:
                await client.stop()

            # Reload from disk in a fresh client instance -> pin & rename persist
            client2 = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_server],
                meta_path=meta_file,
            )
            try:
                await client2.start()
                sessions2 = await client2.list_sessions()
                self.assertEqual([s["sessionId"] for s in sessions2], ["sess-2", "sess-1"])
                self.assertEqual(sessions2[0]["title"], "My Pinned HA Project")
                self.assertTrue(sessions2[0]["pinned"])

                # Blank title resets to original title, unpin restores original order
                await client2.rename_session("sess-2", "")
                sessions3 = await client2.pin_session("sess-2", False)
                self.assertEqual([s["sessionId"] for s in sessions3], ["sess-1", "sess-2"])
                self.assertEqual(sessions3[1]["title"], "Older Chat")
            finally:
                await client2.stop()

    async def test_opt_in_turbo_mode_toggle(self) -> None:
        fake_server = r"""
import json, sys

skip = "--dangerously-skip-permissions" in sys.argv

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "Fake", "version": "0.1"}, "agentCapabilities": {"loadSession": True}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "sessionId": "sess-1",
            "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}, {"id": "accept-edits", "name": "Accept edits"}, {"id": "plan", "name": "Plan"}]},
        }})
    elif method == "session/load":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "sessionId": msg["params"]["sessionId"],
            "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}, {"id": "accept-edits", "name": "Accept edits"}, {"id": "plan", "name": "Plan"}]},
        }})
    elif method == "session/set_mode":
        send({"jsonrpc": "2.0", "id": mid, "result": {"skipFlag": skip}})
"""
        # 1. Default (allow_turbo=False) refuses turbo even if default_mode="turbo"
        c_safe = ACPClient(
            cwd="/tmp",
            command=[sys.executable, "-u", "-c", fake_server],
            default_mode="turbo",
            allow_turbo=False,
        )
        try:
            await c_safe.start()
            snap = await c_safe.new_session()
            self.assertFalse(snap["allowTurbo"])
            self.assertFalse(snap["turboMode"])
            self.assertNotIn("--dangerously-skip-permissions", c_safe.command)
            with self.assertRaises(RuntimeError):
                await c_safe.set_mode("turbo")
        finally:
            await c_safe.stop()

        # 2. Opted in (allow_turbo=True) allows live switching default -> turbo -> plan -> default
        c_opt = ACPClient(
            cwd="/tmp",
            command=[sys.executable, "-u", "-c", fake_server],
            default_mode="default",
            allow_turbo=True,
        )
        try:
            await c_opt.start()
            snap = await c_opt.new_session()
            self.assertTrue(snap["allowTurbo"])
            self.assertFalse(snap["turboMode"])

            await c_opt.set_mode("turbo")
            self.assertTrue(c_opt.snapshot()["turboMode"])
            self.assertIn("--dangerously-skip-permissions", c_opt.command)
            self.assertEqual(c_opt.active_session_id, "sess-1")

            await c_opt.set_mode("plan")
            self.assertEqual(c_opt.modes["currentModeId"], "plan")
            self.assertIn("--dangerously-skip-permissions", c_opt.command)

            await c_opt.set_mode("default")
            self.assertFalse(c_opt.snapshot()["turboMode"])
            self.assertNotIn("--dangerously-skip-permissions", c_opt.command)
            self.assertEqual(c_opt.active_session_id, "sess-1")
        finally:
            await c_opt.stop()

    async def test_prompt_queue_while_running_and_remove(self) -> None:
        fake_server = r"""
import json, sys, threading, time

lock = threading.Lock()
seen_prompts = []

def send(obj):
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

def run_prompt(mid, sid, text):
    time.sleep(0.18)
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Echo: {text}"}}}})
    send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "Fake", "version": "0.1"}, "agentCapabilities": {"loadSession": True}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-q"}})
    elif method == "session/prompt":
        sid = msg["params"]["sessionId"]
        txt = msg["params"]["prompt"][0]["text"]
        seen_prompts.append(txt)
        threading.Thread(target=run_prompt, args=(mid, sid, txt), daemon=True).start()
    elif method == "session/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessions": [], "seen": seen_prompts}})
"""
        client = ACPClient(cwd="/tmp", command=[sys.executable, "-u", "-c", fake_server])
        try:
            await client.start()
            await client.new_session()

            res1 = await client.send_prompt("First task")
            self.assertFalse(res1["queued"])
            self.assertTrue(client.is_running)

            # Queue two follow-ups while running, then remove the first queued one
            res2 = await client.send_prompt("Drop me")
            res3 = await client.send_prompt("Second task")
            self.assertTrue(res2["queued"])
            self.assertTrue(res3["queued"])
            self.assertEqual(len(client.snapshot()["queuedPrompts"]), 2)

            remaining_q = await client.remove_queued_prompt(item_id=res2["id"])
            self.assertEqual([q["text"] for q in remaining_q], ["Second task"])

            # Wait for both First task and auto-dispatched Second task to finish
            for _ in range(40):
                if not client.is_running and not client.snapshot()["queuedPrompts"]:
                    break
                await asyncio.sleep(0.05)

            self.assertFalse(client.is_running)
            self.assertEqual(client.snapshot()["queuedPrompts"], [])
            res = await client._request("session/list", {"cwd": "/tmp"}, timeout=5.0)
            self.assertEqual(res.get("seen"), ["First task", "Second task"])
        finally:
            await client.stop()

    async def test_background_activity_tracking_for_timer_subagent_and_task(self) -> None:
        client = ACPClient(cwd="/tmp")
        client.active_session_id = "sess-bg"
        client._session_states["sess-bg"] = client._default_state

        # 1. Schedule timer
        await client._handle_session_update(
            {
                "sessionId": "sess-bg",
                "update": {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-timer",
                    "name": "schedule",
                    "status": "completed",
                    "args": {"DurationSeconds": 45, "Prompt": "Check deployment"},
                },
            }
        )
        # 2. Subagent
        await client._handle_session_update(
            {
                "sessionId": "sess-bg",
                "update": {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-sub",
                    "name": "invoke_subagent",
                    "status": "completed",
                    "args": {"Role": "Icon Designer", "TypeName": "image-generator"},
                    "rawOutput": '{"conversationId": "sub-123"}',
                },
            }
        )
        # 3. Backgrounded run_command
        await client._handle_session_update(
            {
                "sessionId": "sess-bg",
                "update": {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "tc-cmd",
                    "name": "run_command",
                    "status": "completed",
                    "args": {"toolSummary": "Build container"},
                    "rawOutput": "Tool is running as a background task with task id: sess-bg/task-9",
                },
            }
        )

        acts = client.snapshot()["backgroundActivities"]
        kinds = {a["kind"]: a for a in acts}
        self.assertEqual(set(kinds.keys()), {"timer", "subagent", "task"})
        self.assertIsNotNone(kinds["timer"]["fireAt"])
        self.assertIn("Icon Designer", kinds["subagent"]["label"])
        self.assertEqual(kinds["task"]["label"], "Build container")

        # Killing subagent and task removes them cleanly
        await client._handle_session_update(
            {
                "sessionId": "sess-bg",
                "update": {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-kill-sub",
                    "name": "manage_subagents",
                    "args": {"Action": "kill_all"},
                },
            }
        )
        await client._handle_session_update(
            {
                "sessionId": "sess-bg",
                "update": {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-kill-task",
                    "name": "manage_task",
                    "args": {"Action": "kill", "TaskId": "sess-bg/task-9"},
                },
            }
        )
        remaining_kinds = [a["kind"] for a in client.snapshot()["backgroundActivities"]]
        self.assertEqual(remaining_kinds, ["timer"])

    async def test_run_cli_info_redacts_bearer_tokens(self) -> None:
        client = ACPClient(cwd="/tmp")
        fake_cli = [
            sys.executable,
            "-c",
            "print('home-assistant http enabled Authorization: Bearer SUPER_SECRET_TOKEN_999')",
        ]
        res = await client.run_cli_info("mcp", cli_prefix=fake_cli)
        self.assertEqual(res["command"], "mcp")
        self.assertNotIn("SUPER_SECRET_TOKEN_999", res["text"])
        self.assertIn("Bearer [REDACTED]", res["text"])

    async def test_delete_ghost_session_not_found_purges_and_hides_persistently(self) -> None:
        import sqlite3
        import tempfile

        fake_server = r"""
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "Fake", "version": "0.1"}, "agentCapabilities": {"loadSession": True}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-keep"}})
    elif method == "session/load":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": msg["params"]["sessionId"]}})
    elif method == "session/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessions": [
            {"sessionId": "sess-keep", "title": "Real Chat"},
            {"sessionId": "sess-ghost", "title": ""},
        ]}})
"""
        fake_clean_not_found = (
            "import sys; sid = sys.argv[-1]; "
            "sys.stderr.write(f'Error: conversation \"{sid}\" not found\\n'); "
            "sys.exit(1)"
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_home = Path(tmp) / "home"
            cli_dir = tmp_home / ".gemini" / "antigravity-cli"
            (cli_dir / "conversations").mkdir(parents=True)
            (cli_dir / "brain" / "sess-ghost").mkdir(parents=True)
            (cli_dir / "brain" / "sess-ghost" / "note.md").write_text("orphan", encoding="utf-8")
            db_path = cli_dir / "conversation_summaries.db"
            with sqlite3.connect(str(db_path)) as con:
                con.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT)")
                con.execute("INSERT INTO conversation_summaries VALUES ('sess-keep', 'Real Chat')")
                con.execute("INSERT INTO conversation_summaries VALUES ('sess-ghost', '')")
                con.commit()

            meta_file = Path(tmp) / "session_meta.json"
            env = {"HOME": str(tmp_home)}
            client = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_server],
                clean_command=[sys.executable, "-c", fake_clean_not_found],
                meta_path=meta_file,
                env=env,
            )
            try:
                await client.start()
                await client.new_session()
                remaining = await client.delete_session("sess-ghost")
                self.assertEqual([s["sessionId"] for s in remaining], ["sess-keep"])
                self.assertFalse((cli_dir / "brain" / "sess-ghost").exists())
                with sqlite3.connect(str(db_path)) as con:
                    ids = [r[0] for r in con.execute("SELECT conversation_id FROM conversation_summaries").fetchall()]
                self.assertEqual(ids, ["sess-keep"])
            finally:
                await client.stop()

            # A restarted client reading the same session_meta.json still hides the ghost
            client2 = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_server],
                meta_path=meta_file,
                env=env,
            )
            try:
                await client2.start()
                listed = await client2.list_sessions()
                self.assertEqual([s["sessionId"] for s in listed], ["sess-keep"])
            finally:
                await client2.stop()

    async def test_new_session_applies_default_model_and_effort_from_settings(self) -> None:
        import tempfile

        fake_server = r"""
import json, sys

state = {"model": "gemini-4-neon", "thought_level": "high"}

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

def cfg():
    return [
        {
            "id": "model",
            "name": "Model",
            "currentValue": state["model"],
            "options": [
                {"value": "gemini-4-neon", "name": "Gemini 4 Neon"},
                {"value": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen"},
                {"value": "gemini-pro-orchestrator-neon", "name": "Orchestrator (Neon)"},
            ],
        },
        {
            "id": "thought_level",
            "name": "Thinking Level",
            "currentValue": state["thought_level"],
            "options": [
                {"value": "low", "name": "Low"},
                {"value": "medium", "name": "Medium"},
                {"value": "high", "name": "High"},
                {"value": "xhigh", "name": "Extra"},
            ],
        },
    ]

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "Fake"}}})
    elif method == "session/new":
        state["model"] = "gemini-4-neon"
        state["thought_level"] = "high"
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": "sess-new",
                "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}]},
                "configOptions": cfg(),
            },
        })
    elif method == "session/set_config_option":
        cid = msg["params"]["configId"]
        val = msg["params"]["value"]
        state[cid] = val
        send({"jsonrpc": "2.0", "id": mid, "result": {"configOptions": cfg()}})
"""

        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            settings_file.write_text(json.dumps({"model": "Gemini 4 Hydrogen (Medium)"}), encoding="utf-8")
            client = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_server],
                meta_path=Path(tmp) / "meta.json",
                settings_path=settings_file,
            )
            try:
                await client.start()
                snap = await client.new_session()
                opts = {o["id"]: o["currentValue"] for o in snap["configOptions"]}
                self.assertEqual(opts["model"], "gemini-4-hydrogen")
                self.assertEqual(opts["thought_level"], "medium")

                # Preserve non-effort parentheses like Orchestrator (Neon)
                settings_file.write_text(json.dumps({"model": "Orchestrator (Neon)"}), encoding="utf-8")
                snap2 = await client.new_session()
                opts2 = {o["id"]: o["currentValue"] for o in snap2["configOptions"]}
                self.assertEqual(opts2["model"], "gemini-pro-orchestrator-neon")

                # Support CLI model ID with effort suffix
                settings_file.write_text(json.dumps({"model": "gemini-4-hydrogen-low"}), encoding="utf-8")
                snap3 = await client.new_session()
                opts3 = {o["id"]: o["currentValue"] for o in snap3["configOptions"]}
                self.assertEqual(opts3["model"], "gemini-4-hydrogen")
                self.assertEqual(opts3["thought_level"], "low")
            finally:
                await client.stop()

    async def test_set_mode_syncs_mode_config_option(self) -> None:
        import tempfile

        fake_server = r"""
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "Fake"}}})
    elif method == "session/new":
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": "sess-mode",
                "modes": {
                    "currentModeId": "default",
                    "availableModes": [
                        {"id": "default", "name": "Default"},
                        {"id": "accept-edits", "name": "Accept edits"},
                        {"id": "auto", "name": "Auto"},
                    ],
                },
                "configOptions": [
                    {
                        "id": "mode",
                        "name": "Mode",
                        "currentValue": "default",
                        "options": [
                            {"value": "default", "name": "Default"},
                            {"value": "accept-edits", "name": "Accept edits"},
                            {"value": "auto", "name": "Auto"},
                        ],
                    }
                ],
            },
        })
    elif method == "session/set_mode":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
"""

        with tempfile.TemporaryDirectory() as tmp:
            client = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_server],
                default_mode="accept-edits",
                meta_path=Path(tmp) / "meta.json",
                settings_path=Path(tmp) / "settings.json",
            )
            try:
                await client.start()
                snap = await client.new_session()
                self.assertEqual(snap["modes"]["currentModeId"], "accept-edits")
                mode_opt = next(o for o in snap["configOptions"] if o["id"] == "mode")
                self.assertEqual(mode_opt["currentValue"], "accept-edits")

                await client.set_mode("auto")
                snap2 = client.snapshot()
                self.assertEqual(snap2["modes"]["currentModeId"], "auto")
                mode_opt2 = next(o for o in snap2["configOptions"] if o["id"] == "mode")
                self.assertEqual(mode_opt2["currentValue"], "auto")
            finally:
                await client.stop()

    async def test_artifacts_list_read_and_security_boundaries(self) -> None:
        import os
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            tmp_home = Path(tmp) / "home"
            brain_dir = tmp_home / ".gemini" / "antigravity-cli" / "brain" / "sess-art"
            brain_dir.mkdir(parents=True)

            (brain_dir / "plan.md").write_text("# Plan\n\nAll good.\n", encoding="utf-8")
            (brain_dir / "plan.md.metadata.json").write_text(
                json.dumps({"summary": "My plan summary", "requestFeedback": True, "userFacing": True}),
                encoding="utf-8",
            )
            (brain_dir / "preview.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
            (brain_dir / "evil.svg").write_text("<svg onload=alert(1)></svg>", encoding="utf-8")
            (brain_dir / "bundle.zip").write_bytes(b"PK\x03\x04fakezip")
            (brain_dir / "bad.exe").write_bytes(b"MZfake")
            (brain_dir / ".secret.md").write_text("hidden", encoding="utf-8")
            outside = Path(tmp) / "outside.md"
            outside.write_text("outside secret", encoding="utf-8")
            os.symlink(outside, brain_dir / "link.md")

            scratch_dir = brain_dir / "scratch"
            scratch_dir.mkdir()
            (scratch_dir / "report.csv").write_text("k,v\na,1\n", encoding="utf-8")
            (scratch_dir / "nested").mkdir()
            (scratch_dir / "nested" / "deep.txt").write_text("too deep", encoding="utf-8")
            os.symlink(outside, scratch_dir / "escape.md")

            meta_file = Path(tmp) / "meta.json"
            client = ACPClient(cwd="/tmp", meta_path=meta_file, env={"HOME": str(tmp_home)})

            # Listing includes top-level artifacts + scratch/ files and skips dotfiles,
            # metadata.json, symlinks, nested dirs, and unsupported extensions (.exe)
            listed = client.list_artifacts("sess-art")
            names = {a["name"]: a for a in listed["artifacts"]}
            self.assertEqual(
                set(names.keys()),
                {"plan.md", "preview.png", "evil.svg", "bundle.zip", "scratch/report.csv"},
            )
            self.assertEqual(names["plan.md"]["summary"], "My plan summary")
            self.assertTrue(names["plan.md"]["requestFeedback"])
            self.assertEqual(names["plan.md"]["scope"], "artifact")
            self.assertEqual(names["preview.png"]["kind"], "image")
            self.assertEqual(names["bundle.zip"]["kind"], "file")
            self.assertEqual(names["evil.svg"]["kind"], "file")
            self.assertEqual(names["scratch/report.csv"]["scope"], "scratch")
            self.assertEqual(names["scratch/report.csv"]["displayName"], "report.csv")
            self.assertTrue(names["scratch/report.csv"]["downloadable"])

            # Reading valid markdown, scratch text, and binary artifacts works
            art = client.read_artifact("plan.md", "sess-art")
            self.assertEqual(art["kind"], "markdown")
            self.assertIn("# Plan", art["content"])
            self.assertFalse(art["truncated"])
            self.assertTrue(art["downloadable"])

            scratch_art = client.read_artifact("scratch/report.csv", "sess-art")
            self.assertEqual(scratch_art["kind"], "text")
            self.assertEqual(scratch_art["scope"], "scratch")
            self.assertIn("k,v", scratch_art["content"])

            zip_art = client.read_artifact("bundle.zip", "sess-art")
            self.assertEqual(zip_art["kind"], "file")
            self.assertNotIn("content", zip_art)
            self.assertTrue(zip_art["downloadable"])

            # Inline image resolver still allows PNG and strictly blocks SVG, markdown,
            # zip, symlinks, and traversal
            img_path, mime = client.resolve_artifact_image("sess-art", "preview.png")
            self.assertEqual(mime, "image/png")
            self.assertEqual(img_path.name, "preview.png")
            for bad in (
                "evil.svg",
                "plan.md",
                "bundle.zip",
                "../outside.md",
                "link.md",
                ".secret.md",
                "plan.md.metadata.json",
                "scratch/report.csv",
            ):
                with self.assertRaises((ValueError, FileNotFoundError)):
                    client.resolve_artifact_image("sess-art", bad)

            # Download resolver serves allowed artifacts + scratch files strictly as
            # application/octet-stream attachments and blocks traversal/symlinks/disallowed exts
            dl_path, dl_name, dl_mime = client.resolve_artifact_download("sess-art", "scratch/report.csv")
            self.assertEqual(dl_path.name, "report.csv")
            self.assertEqual(dl_name, "report.csv")
            self.assertEqual(dl_mime, "application/octet-stream")

            svg_path, svg_name, svg_mime = client.resolve_artifact_download("sess-art", "evil.svg")
            self.assertEqual(svg_name, "evil.svg")
            self.assertEqual(svg_mime, "application/octet-stream")

            for bad_dl in (
                "../outside.md",
                "link.md",
                ".secret.md",
                "plan.md.metadata.json",
                "bad.exe",
                "scratch/../outside.md",
                "scratch/escape.md",
                "scratch/nested/deep.txt",
                "other/plan.md",
            ):
                with self.assertRaises((ValueError, FileNotFoundError)):
                    client.resolve_artifact_download("sess-art", bad_dl)
                with self.assertRaises((ValueError, FileNotFoundError)):
                    client.read_artifact(bad_dl, "sess-art")

            # Symlinked scratch/ directory is rejected
            bad_sess = tmp_home / ".gemini" / "antigravity-cli" / "brain" / "sess-sym"
            bad_sess.mkdir(parents=True)
            outside_dir = Path(tmp) / "outside_dir"
            outside_dir.mkdir()
            (outside_dir / "leak.txt").write_text("secret", encoding="utf-8")
            os.symlink(outside_dir, bad_sess / "scratch")
            self.assertEqual(client.list_artifacts("sess-sym")["artifacts"], [])
            with self.assertRaises((ValueError, FileNotFoundError)):
                client.resolve_artifact_download("sess-sym", "scratch/leak.txt")

            # HTTP endpoint sets attachment + nosniff + no-store for ?download=1
            from aiohttp.test_utils import TestClient, TestServer
            import server as server_mod

            web_app = server_mod.create_app(acp=client, ttyd_url="")
            web_app.on_startup.clear()
            web_app.on_cleanup.clear()
            async with TestClient(TestServer(web_app)) as tc:
                resp = await tc.get("/api/artifact-file?session=sess-art&name=scratch/report.csv&download=1")
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "application/octet-stream")
                self.assertEqual(resp.headers.get("Content-Disposition"), 'attachment; filename="report.csv"')
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
                self.assertEqual(await resp.text(), "k,v\na,1\n")

                # Inline SVG without download=1 is still blocked with 400
                resp_svg = await tc.get("/api/artifact-file?session=sess-art&name=evil.svg")
                self.assertEqual(resp_svg.status, 400)

            # load_session validates session ID
            with self.assertRaises(ValueError):
                await client.load_session("../bad-id")

            # _save_session_meta writes 0600 permissions
            client._session_meta["sess-art"] = {"pinned": True}
            client._save_session_meta()
            self.assertEqual(stat.S_IMODE(meta_file.stat().st_mode), 0o600)

    async def test_message_timestamps_live_and_transcript_backfill(self) -> None:
        import os
        import tempfile
        import artifacts as artifacts_mod

        events: list[dict] = []
        perm_ready = asyncio.Event()
        turn_done = asyncio.Event()

        async def on_event(ev: dict) -> None:
            events.append(ev)
            if ev.get("type") == "permission_request":
                perm_ready.set()
            elif ev.get("type") == "turn_end":
                turn_done.set()

        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            env = {**os.environ, "HOME": str(fake_home)}

            # 1. Live turn: user + assistant text bubbles get ISO UTC timestamps;
            #    thought, tool_call, and plan items do NOT.
            client = ACPClient(
                command=[sys.executable, "-u", "-c", FAKE_ACP_SERVER],
                cwd="/tmp",
                env=env,
            )
            unsub = client.subscribe(on_event)
            try:
                await client.start()
                await client.new_session()
                events.clear()
                await client.send_prompt("Hello timestamp test")
                await asyncio.wait_for(perm_ready.wait(), timeout=5.0)
                perm_ev = next(e for e in events if e.get("type") == "permission_request")
                await client.respond_permission(
                    perm_ev["permission"]["requestId"],
                    option_id="allow_once",
                )
                await asyncio.wait_for(turn_done.wait(), timeout=5.0)

                user_items = [it for it in client.timeline if it.get("type") == "user"]
                asst_items = [it for it in client.timeline if it.get("type") == "assistant"]
                non_text_items = [
                    it for it in client.timeline if it.get("type") in ("thought", "tool_call", "plan")
                ]
                self.assertTrue(user_items)
                self.assertTrue(asst_items)
                self.assertTrue(non_text_items)
                for it in user_items + asst_items:
                    self.assertRegex(str(it.get("timestamp") or ""), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
                for it in non_text_items:
                    self.assertNotIn("timestamp", it)

                turn_starts = [e for e in events if e.get("type") == "turn_start"]
                asst_chunks = [e for e in events if e.get("type") == "assistant_chunk"]
                self.assertTrue(turn_starts and turn_starts[0]["userItem"].get("timestamp"))
                self.assertTrue(asst_chunks and asst_chunks[0].get("timestamp"))
            finally:
                unsub()
                await client.stop()

            # 2. Historical transcript.jsonl backfill (unwrapping <USER_REQUEST> tags)
            sid = "sess-hist-ts"
            logs_dir = fake_home / ".gemini" / "antigravity-cli" / "brain" / sid / ".system_generated" / "logs"
            logs_dir.mkdir(parents=True)
            transcript_lines = [
                json.dumps({
                    "type": "USER_INPUT",
                    "created_at": "2026-12-12T07:26:04Z",
                    "content": "<USER_REQUEST>\nTurn on living room lamp\n</USER_REQUEST>\n<ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>",
                }),
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-12T07:26:06Z",
                    "thinking": "no text content, only tool call",
                    "tool_calls": [{"name": "run_command"}],
                }),
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-12T07:26:12Z",
                    "content": "Done! Living room lamp is now on.",
                }),
            ]
            (logs_dir / "transcript.jsonl").write_text("\n".join(transcript_lines) + "\n", encoding="utf-8")

            timeline = [
                {"type": "user", "text": "Turn on living room lamp"},
                {"type": "thought", "text": "checking entity"},
                {"type": "tool_call", "toolCallId": "tc1", "name": "run_command"},
                {"type": "assistant", "text": "Done! Living room lamp is now on."},
            ]
            matched = artifacts_mod.backfill_timeline_timestamps(sid, timeline, env=env)
            self.assertEqual(matched, 2)
            self.assertEqual(timeline[0].get("timestamp"), "2026-12-12T07:26:04Z")
            self.assertNotIn("timestamp", timeline[1])
            self.assertNotIn("timestamp", timeline[2])
            self.assertEqual(timeline[3].get("timestamp"), "2026-12-12T07:26:12Z")

    def test_parse_acp_usage_markdown_standard_and_edge_cases(self) -> None:
        sample = """### Session
- Context: 42,150 / 1,048,576 tokens (4%)
- Total tokens: 128,400 (input: 100,000, output: 28,400)
- Cached tokens: 64,000

### Quota
- **Gemini Models**
  - Weekly Limit Remaining: 87% (resets 2026-12-20 06:24 IST)
  - Five Hour Limit Remaining: 99% (resets 2026-12-15 16:15 IST)
- **Claude and GPT models**
  - Weekly Limit Remaining: 100% (resets 2026-12-22 14:14 IST)
- **Workspace Shared Pool**
  - Managed by your organization administrator
"""
        parsed = parse_acp_usage_markdown(sample)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["source"], "acp")
        self.assertEqual(parsed["session"]["context_used"], 42150)
        self.assertEqual(parsed["session"]["context_size"], 1048576)
        self.assertEqual(parsed["session"]["context_percent"], 4)
        self.assertEqual(parsed["session"]["total_tokens"], 128400)
        self.assertEqual(parsed["session"]["total_tokens_detail"], "input: 100,000, output: 28,400")
        self.assertEqual(parsed["session"]["details"], [{"label": "Cached tokens", "value": "64,000"}])

        self.assertEqual(len(parsed["groups"]), 3)
        self.assertEqual(parsed["groups"][0]["name"], "Gemini Models")
        self.assertEqual(len(parsed["groups"][0]["buckets"]), 2)
        self.assertAlmostEqual(parsed["groups"][0]["buckets"][0]["remaining_fraction"], 0.87)
        self.assertEqual(parsed["groups"][0]["buckets"][0]["reset_text"], "Resets 2026-12-20 06:24 IST")
        self.assertEqual(parsed["groups"][2]["name"], "Workspace Shared Pool")
        self.assertEqual(parsed["groups"][2]["buckets"], [])
        self.assertIn("Managed by your organization", parsed["groups"][2]["description"])

        # Unrecognized text returns None so callers fall back to CLI
        self.assertIsNone(parse_acp_usage_markdown("Sorry, I cannot help with that."))
        self.assertIsNone(parse_acp_usage_markdown(""))

    async def test_acp_usage_preferred_when_idle_and_does_not_pollute_timeline(self) -> None:
        fake_usage_server = r"""
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "FakeAgy", "version": "1.5.31"}}})
    elif method == "session/new":
        sid = "sess-usage-1"
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid, "modes": {"currentModeId": "default", "availableModes": []}}})
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "available_commands_update",
                    "availableCommands": [{"name": "usage", "description": "Show session token usage and account quota"}],
                },
            },
        })
    elif method == "session/prompt":
        sid = params.get("sessionId")
        prompt_text = ((params.get("prompt") or [{}])[0]).get("text", "")
        if prompt_text == "/usage":
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"sessionId": sid, "update": {"sessionUpdate": "usage_update", "used": 25000, "size": 100000}},
            })
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {
                            "type": "text",
                            "text": (
                                "### Session\n"
                                "- Context: 25,000 / 100,000 tokens (25%)\n"
                                "- Total tokens: 61,500\n\n"
                                "### Quota\n"
                                "- **Gemini Models**\n"
                                "  - Weekly Limit Remaining: 91% (resets 2026-12-20 06:24 IST)\n"
                            ),
                        },
                    },
                },
            })
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        else:
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Normal reply"}},
                },
            })
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
"""
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        failing_cli = [sys.executable, "-c", "import sys; sys.exit(99)"]
        client = ACPClient(cwd="/tmp", command=[sys.executable, "-u", "-c", fake_usage_server])
        client.subscribe(on_event)
        try:
            await client.start()
            await client.new_session()
            # Wait briefly for async available_commands_update notification
            for _ in range(30):
                if client._acp_supports_usage():
                    break
                await asyncio.sleep(0.02)
            self.assertTrue(client._acp_supports_usage())

            res = await client.run_cli_info("usage", cli_prefix=failing_cli)
            self.assertEqual(res["command"], "usage")
            self.assertEqual(res["data"]["source"], "acp")
            self.assertEqual(res["data"]["session"]["context_used"], 25000)
            self.assertEqual(res["data"]["session"]["context_size"], 100000)
            self.assertEqual(res["data"]["session"]["total_tokens"], 61500)
            self.assertEqual(res["data"]["groups"][0]["name"], "Gemini Models")
            self.assertAlmostEqual(res["data"]["groups"][0]["buckets"][0]["remaining_fraction"], 0.91)

            # Live context usage was updated and broadcast, while timeline stayed clean
            self.assertEqual(client.usage, {"used": 25000, "size": 100000})
            self.assertTrue(any(e.get("type") == "usage_update" for e in events))
            self.assertFalse(any(e.get("type") == "assistant_chunk" for e in events))
            self.assertEqual(client.snapshot()["timeline"], [])
        finally:
            await client.stop()

    async def test_acp_usage_falls_back_to_cli_when_busy_or_unsupported(self) -> None:
        cli_payload = json.dumps({
            "response": "Gemini Models\tWeekly\t80%",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [{"name": "Weekly Limit Remaining", "remaining_fraction": 0.8}],
                        }
                    ]
                },
            },
        })
        fake_cli = [sys.executable, "-c", f"print({cli_payload!r})"]

        client = ACPClient(cwd="/tmp", command=[sys.executable, "-u", "-c", FAKE_ACP_SERVER])
        try:
            await client.start()
            await client.new_session()
            client.usage = {"used": 5000, "size": 50000}

            # 1) FAKE_ACP_SERVER does not advertise `usage` -> falls back directly to CLI
            self.assertFalse(client._acp_supports_usage())
            res_unsupported = await client.run_cli_info("usage", cli_prefix=fake_cli)
            self.assertEqual(res_unsupported["data"]["source"], "cli")
            self.assertEqual(res_unsupported["data"]["groups"][0]["name"], "Gemini Models")
            self.assertEqual(res_unsupported["data"]["session"]["context_used"], 5000)
            self.assertEqual(res_unsupported["data"]["session"]["context_percent"], 10)

            # 2) Even if `usage` IS advertised, when a turn is running on active session -> falls back to CLI
            client.available_commands = [{"name": "usage", "description": "Show usage"}]
            sid = client.active_session_id
            assert sid is not None
            blocker = asyncio.create_task(asyncio.sleep(5))
            client._running_tasks[sid] = blocker
            try:
                res_busy = await client.run_cli_info("usage", cli_prefix=fake_cli)
                self.assertEqual(res_busy["data"]["source"], "cli")
                self.assertEqual(res_busy["data"]["groups"][0]["name"], "Gemini Models")
            finally:
                client._running_tasks.pop(sid, None)
                blocker.cancel()
                try:
                    await blocker
                except asyncio.CancelledError:
                    pass
        finally:
            await client.stop()

    async def test_send_prompt_waits_for_inflight_internal_usage_probe(self) -> None:
        fake_slow_usage_server = r"""
import json, sys, time

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "FakeAgy", "version": "1.5.31"}}})
    elif method == "session/new":
        sid = "sess-sync-1"
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid, "modes": {"currentModeId": "default", "availableModes": []}}})
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {"sessionUpdate": "available_commands_update", "availableCommands": [{"name": "usage"}]},
            },
        })
    elif method == "session/prompt":
        sid = params.get("sessionId")
        prompt_text = ((params.get("prompt") or [{}])[0]).get("text", "")
        if prompt_text == "/usage":
            time.sleep(0.15)
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "### Session\n- Context: 10 / 100 tokens (10%)\n- Total tokens: 10\n"},
                    },
                },
            })
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        else:
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Echo: {prompt_text}"}},
                },
            })
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
"""
        client = ACPClient(cwd="/tmp", command=[sys.executable, "-u", "-c", fake_slow_usage_server])
        try:
            await client.start()
            await client.new_session()
            for _ in range(30):
                if client._acp_supports_usage():
                    break
                await asyncio.sleep(0.02)

            usage_task = asyncio.create_task(client.run_cli_info("usage"))
            await asyncio.sleep(0.03)
            prompt_res = await client.send_prompt("Hello after usage")
            usage_res = await usage_task

            self.assertFalse(prompt_res["queued"])
            self.assertEqual(usage_res["data"]["session"]["total_tokens"], 10)

            sid = client.active_session_id
            assert sid is not None
            running = client._running_tasks.get(sid)
            if running:
                await asyncio.wait_for(running, timeout=3.0)

            timeline = client.snapshot()["timeline"]
            texts = [(i["type"], i["text"]) for i in timeline]
            self.assertEqual(texts, [("user", "Hello after usage"), ("assistant", "Echo: Hello after usage")])
        finally:
            await client.stop()

    async def test_btw_runs_mid_turn_auto_denies_permissions_and_promotes_cleanly(self) -> None:
        import tempfile

        fake_btw_server = r"""
import json, sys, threading, time

lock = threading.Lock()
state = {
    "fork_counter": 0,
    "closed": [],
    "cancelled": [],
    "perm_outcomes": [],
    "sessions": [{"sessionId": "sess-main", "title": "Main Chat"}],
    "perm_event": threading.Event(),
    "last_perm_res": None,
}

def send(obj):
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

def run_main_turn(mid, sid):
    time.sleep(0.25)
    send({
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {
            "sessionId": sid,
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Main finished"}},
        },
    })
    send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})

def run_btw_turn(mid, sid):
    send({
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {
            "sessionId": sid,
            "update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "name": "read_file", "title": "Read app.py", "status": "completed"},
        },
    })
    send({
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {
            "sessionId": sid,
            "update": {"sessionUpdate": "tool_call", "toolCallId": "tc-2", "name": "run_command", "title": "Run shell", "status": "in_progress"},
        },
    })
    # Request permission on fork -> client must auto-deny with reject_once
    state["perm_event"].clear()
    send({
        "jsonrpc": "2.0",
        "id": "perm-btw-1",
        "method": "session/request_permission",
        "params": {
            "sessionId": sid,
            "toolCall": {"toolCallId": "tc-2", "name": "run_command"},
            "options": [
                {"optionId": "allow_once", "kind": "allow_once", "name": "Allow"},
                {"optionId": "reject_once", "kind": "reject_once", "name": "Reject"},
            ],
        },
    })
    state["perm_event"].wait(timeout=3.0)
    outcome = state["last_perm_res"]
    send({
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {
            "sessionId": sid,
            "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"Side answer (perm={outcome})"},
            },
        },
    })
    send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    if "result" in msg and msg.get("id") == "perm-btw-1":
        out = ((msg.get("result") or {}).get("outcome") or {}).get("optionId") or ((msg.get("result") or {}).get("outcome") or {}).get("outcome")
        state["perm_outcomes"].append(out)
        state["last_perm_res"] = out
        state["perm_event"].set()
        continue
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "FakeAgy", "version": "1.5.31"}, "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"fork": {}, "close": {}, "list": {}, "load": {}}}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-main", "modes": {"currentModeId": "default", "availableModes": []}}})
    elif method == "session/fork":
        state["fork_counter"] += 1
        fsid = f"sess-btw-{state['fork_counter']}"
        state["sessions"].append({"sessionId": fsid, "title": "Forked"})
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": fsid, "modes": {"currentModeId": "default", "availableModes": []}}})
    elif method == "session/close":
        state["closed"].append(params.get("sessionId"))
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method == "session/cancel":
        state["cancelled"].append(params.get("sessionId"))
    elif method == "session/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessions": list(state["sessions"])}})
    elif method == "session/load":
        sid = params.get("sessionId")
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid, "modes": {"currentModeId": "default", "availableModes": []}}})
    elif method == "session/prompt":
        sid = params.get("sessionId")
        if sid == "sess-main":
            threading.Thread(target=run_main_turn, args=(mid, sid), daemon=True).start()
        else:
            threading.Thread(target=run_btw_turn, args=(mid, sid), daemon=True).start()
"""
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        with tempfile.TemporaryDirectory() as tmp:
            meta_file = Path(tmp) / "session_meta.json"
            client = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_btw_server],
                meta_path=meta_file,
            )
            client.subscribe(on_event)
            try:
                await client.start()
                await client.new_session()

                # Start a long main turn
                await client.send_prompt("Main task")
                self.assertTrue(client.is_running)

                # Launch /btw mid-turn while main task is still running
                started = await client.start_btw("Where is retry configured?")
                btw_id = started["btwId"]
                fork_sid = started["forkSessionId"]
                self.assertEqual(fork_sid, "sess-btw-1")

                # Wait for /btw task to finish
                btw_task = client._btw_tasks.get(btw_id)
                if btw_task:
                    await asyncio.wait_for(btw_task, timeout=4.0)

                # Main task should still finish cleanly and unpolluted
                main_task = client._running_tasks.get("sess-main")
                if main_task:
                    await asyncio.wait_for(main_task, timeout=4.0)

                # No permission modal was ever popped; permission was auto-denied with reject_once
                self.assertFalse(any(e.get("type") == "permission_request" for e in events))
                self.assertEqual(client._pending_permissions, {})

                btw_end_events = [e for e in events if e.get("type") == "btw_end"]
                self.assertEqual(len(btw_end_events), 1)
                done_item = btw_end_events[0]["item"]
                self.assertEqual(done_item["status"], "done")
                self.assertIn("perm=reject_once", done_item["answer"])
                self.assertIn("run_command", done_item["deniedTools"])
                self.assertEqual(len(done_item["tools"]), 2)

                # Main timeline has ONLY main turn; unpromoted fork is hidden from sidebar
                main_texts = [(i["type"], i["text"]) for i in client.snapshot()["timeline"]]
                self.assertEqual(main_texts, [("user", "Main task"), ("assistant", "Main finished")])
                listed_before = await client.list_sessions()
                self.assertEqual([s["sessionId"] for s in listed_before], ["sess-main"])

                # Promote /btw fork into a real conversation
                promoted = await client.promote_btw(btw_id)
                self.assertEqual(promoted["sessionId"], fork_sid)
                self.assertEqual(client.active_session_id, fork_sid)
                listed_after = [s["sessionId"] for s in promoted["sessions"]]
                self.assertIn(fork_sid, listed_after)
            finally:
                await client.stop()

    async def test_cancel_btw_only_cancels_fork_not_main_session(self) -> None:
        import tempfile

        fake_cancel_server = r"""
import json, sys, threading, time

lock = threading.Lock()
cancel_events = {}
cancelled_ids = []

def send(obj):
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

def run_slow(mid, sid):
    ev = cancel_events.setdefault(sid, threading.Event())
    if ev.wait(timeout=0.35):
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "cancelled"}})
    else:
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Done {sid}"}}}})
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "FakeAgy", "version": "1.5.31"}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-main", "modes": {"currentModeId": "default", "availableModes": []}}})
    elif method == "session/fork":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-btw-cancel", "modes": {"currentModeId": "default", "availableModes": []}}})
    elif method == "session/close":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method == "session/cancel":
        sid = params.get("sessionId")
        cancelled_ids.append(sid)
        cancel_events.setdefault(sid, threading.Event()).set()
    elif method == "session/prompt":
        sid = params.get("sessionId")
        threading.Thread(target=run_slow, args=(mid, sid), daemon=True).start()
"""
        with tempfile.TemporaryDirectory() as tmp:
            client = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_cancel_server],
                meta_path=Path(tmp) / "session_meta.json",
            )
            try:
                await client.start()
                await client.new_session()
                await client.send_prompt("Keep running")
                started = await client.start_btw("Slow side question")
                btw_id = started["btwId"]

                cancelled = await client.cancel_btw(btw_id)
                self.assertTrue(cancelled)
                btw_task = client._btw_tasks.get(btw_id)
                if btw_task:
                    await asyncio.wait_for(btw_task, timeout=3.0)

                main_task = client._running_tasks.get("sess-main")
                if main_task:
                    await asyncio.wait_for(main_task, timeout=3.0)

                btw_item = client._find_btw(btw_id)
                assert btw_item is not None
                self.assertEqual(btw_item.status, "cancelled")
                # Main session completed normally without being cancelled
                self.assertEqual(
                    [(i["type"], i["text"]) for i in client.snapshot()["timeline"]],
                    [("user", "Keep running"), ("assistant", "Done sess-main")],
                )
            finally:
                await client.stop()

    async def test_pdf_text_audio_and_image_attachments_map_to_acp_blocks(self) -> None:
        import base64

        fake_att_server = r"""
import json, sys

captured = []

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "FakeAgy", "version": "1.5.32"}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-att", "modes": {"currentModeId": "default", "availableModes": []}}})
    elif method == "session/prompt":
        blocks = params.get("prompt") or []
        captured.append(blocks)
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": params.get("sessionId"),
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": json.dumps(blocks)},
                },
            },
        })
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
"""
        client = ACPClient(cwd="/tmp", command=[sys.executable, "-u", "-c", fake_att_server])
        try:
            await client.start()
            await client.new_session()

            pdf_b64 = base64.b64encode(b"%PDF-1.4\n%fake\n").decode("ascii")
            img_b64 = base64.b64encode(b"\x89PNG\r\n").decode("ascii")
            aud_b64 = base64.b64encode(b"ID3fake").decode("ascii")

            await client.send_prompt(
                "Inspect these files",
                attachments=[
                    {"kind": "pdf", "name": "../../manual (v2).pdf", "mimeType": "application/pdf", "data": pdf_b64},
                    {"kind": "text", "name": "automations.yaml", "mimeType": "text/yaml", "text": "alias: Test\n"},
                    {"kind": "image", "name": "photo.png", "mimeType": "image/png", "data": img_b64},
                    {"kind": "audio", "name": "memo.mp3", "mimeType": "audio/mpeg", "data": aud_b64},
                ],
            )
            task = client._running_tasks.get("sess-att")
            if task:
                await asyncio.wait_for(task, timeout=3.0)

            tl = client.snapshot()["timeline"]
            self.assertEqual(tl[0]["type"], "user")
            self.assertEqual(len(tl[0]["attachments"]), 4)
            self.assertEqual(tl[0]["attachments"][0]["kind"], "pdf")
            self.assertNotIn("..", tl[0]["attachments"][0]["name"])

            echoed_blocks = json.loads(tl[1]["text"])
            self.assertEqual(echoed_blocks[0], {"type": "text", "text": "Inspect these files"})
            self.assertEqual(echoed_blocks[1]["type"], "resource")
            self.assertEqual(echoed_blocks[1]["resource"]["mimeType"], "application/pdf")
            self.assertEqual(echoed_blocks[1]["resource"]["blob"], pdf_b64)
            self.assertNotIn("..", echoed_blocks[1]["resource"]["uri"])
            self.assertEqual(echoed_blocks[2]["type"], "resource")
            self.assertEqual(echoed_blocks[2]["resource"]["text"], "alias: Test\n")
            self.assertEqual(echoed_blocks[3], {"type": "image", "mimeType": "image/png", "data": img_b64})
            self.assertEqual(echoed_blocks[4], {"type": "audio", "mimeType": "audio/mpeg", "data": aud_b64})

            # Unsupported binary MIME rejected cleanly
            with self.assertRaises(ValueError):
                await client.send_prompt(
                    "Bad file",
                    attachments=[{"name": "app.exe", "mimeType": "application/x-msdownload", "data": img_b64}],
                )
        finally:
            await client.stop()

    async def test_fork_session_with_message_id_tier_and_restart_cleanup(self) -> None:
        import tempfile

        fake_fork_server = r"""
import json, sys

fork_meta_seen = []

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

tier_meta = {
    "antigravity": {
        "tier": {
            "name": "Google AI Pro",
            "id": "g1-pro-tier",
            "upgradeUri": "https://antigravity.google/upgrade",
        }
    }
}

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentInfo": {"name": "FakeAgy", "version": "1.5.32"}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-orig", "modes": {"currentModeId": "default", "availableModes": []}, "_meta": tier_meta}})
    elif method == "session/prompt":
        sid = params.get("sessionId")
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "messageId": "step-msg-42",
                    "content": {"type": "text", "text": "Reply 42"},
                },
            },
        })
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
    elif method == "session/fork":
        fork_meta_seen.append(params.get("_meta"))
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": "sess-fork-42",
                "modes": {"currentModeId": "default", "availableModes": []},
                "_meta": tier_meta,
            },
        })
    elif method == "session/load":
        sid = params.get("sessionId")
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid, "modes": {"currentModeId": "default", "availableModes": []}, "_meta": tier_meta}})
    elif method == "session/list":
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessions": [
                    {"sessionId": "sess-orig", "title": "Original"},
                    {"sessionId": "sess-fork-42", "title": json.dumps(fork_meta_seen)},
                ]
            },
        })
"""
        events: list[dict] = []

        async def on_event(ev: dict) -> None:
            events.append(ev)

        with tempfile.TemporaryDirectory() as tmp:
            client = ACPClient(
                cwd="/tmp",
                command=[sys.executable, "-u", "-c", fake_fork_server],
                meta_path=Path(tmp) / "session_meta.json",
            )
            client.subscribe(on_event)
            try:
                await client.start()
                snap = await client.new_session(user_id="u-alice", is_admin=False)
                self.assertEqual(snap["accountTier"]["name"], "Google AI Pro")
                self.assertEqual(snap["accountTier"]["upgradeUri"], "https://antigravity.google/upgrade")

                await client.send_prompt("First question", session_id="sess-orig", user_id="u-alice", is_admin=False)
                task = client._running_tasks.get("sess-orig")
                if task:
                    await asyncio.wait_for(task, timeout=3.0)

                tl = client.snapshot(session_id="sess-orig", user_id="u-alice", is_admin=False)["timeline"]
                self.assertEqual(tl[1]["messageId"], "step-msg-42")
                self.assertTrue(any(e.get("type") == "assistant_chunk" and e.get("messageId") == "step-msg-42" for e in events))

                # Bob cannot fork Alice's session
                with self.assertRaises(PermissionError):
                    await client.fork_session("sess-orig", message_id="step-msg-42", user_id="u-bob", is_admin=False)

                # Alice forks right after step-msg-42
                forked = await client.fork_session("sess-orig", message_id="step-msg-42", user_id="u-alice", is_admin=False)
                self.assertEqual(forked["sessionId"], "sess-fork-42")
                self.assertEqual(client.session_owner("sess-fork-42"), "u-alice")
                # Confirm exact nested _meta.jetbrains.air.fork.messageId was sent
                res_list = await client._request("session/list", {"cwd": "/tmp"}, timeout=5.0)
                raw_fork_entry = next(s for s in res_list["sessions"] if s["sessionId"] == "sess-fork-42")
                self.assertEqual(
                    json.loads(raw_fork_entry["title"]),
                    [{"jetbrains": {"air": {"fork": {"messageId": "step-msg-42"}}}}],
                )

                # restart() clears accountTier and stale /btw history
                await client.restart()
                self.assertIsNone(client.account_tier)
                self.assertEqual(client._btw_history, {})
            finally:
                await client.stop()


class TestACPClientLive(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(shutil.which("agy"), "agy binary not installed")
    async def test_live_acp_handshake_and_session_ops(self) -> None:
        client = ACPClient(cwd="/homeassistant")
        try:
            init_res = await client.start()
            self.assertTrue(client.connected)
            self.assertIn("Antigravity", init_res.get("agentInfo", {}).get("name", ""))

            snap = await client.new_session()
            self.assertTrue(snap["sessionId"])
            self.assertTrue(len(snap["configOptions"]) >= 2)
            self.assertIn("availableModes", snap["modes"])

            sessions = await client.list_sessions()
            self.assertIsInstance(sessions, list)

            await client.set_mode("plan")
            self.assertEqual(client.modes.get("currentModeId"), "plan")
        finally:
            await client.stop()


if __name__ == "__main__":
    unittest.main()
