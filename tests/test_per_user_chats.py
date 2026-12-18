"""Tests for toggleable per-user chat isolation (Option 1)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

APP_DIR = Path(__file__).resolve().parents[1] / "antigravity-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import server  # noqa: E402
from acp_client import ACPClient  # noqa: E402
from settings_manager import SettingsManager  # noqa: E402

FAKE_ACP_MULTIUSER = r"""
import json, os, sys
from pathlib import Path

state_path = Path(os.environ["FAKE_ACP_STATE"])

def load_state():
    return json.loads(state_path.read_text(encoding="utf-8"))

def save_state(data):
    state_path.write_text(json.dumps(data), encoding="utf-8")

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
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "Fake ACP", "version": "0.1.0"},
                "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"fork": {}}},
            },
        })
    elif method == "session/new":
        st = load_state()
        idx = int(st.get("next_id", 1))
        st["next_id"] = idx + 1
        sid = f"sess-{idx}"
        st["sessions"].insert(0, {
            "sessionId": sid,
            "title": f"Chat {idx}",
            "updatedAt": f"2026-12-15T10:{idx:02d}:00Z",
        })
        save_state(st)
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": sid,
                "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}]},
            },
        })
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "available_commands_update",
                    "availableCommands": [{"name": "usage", "description": "Usage"}],
                },
            },
        })
    elif method == "session/fork":
        st = load_state()
        idx = int(st.get("next_id", 1))
        st["next_id"] = idx + 1
        sid = f"fork-{idx}"
        st["sessions"].insert(0, {
            "sessionId": sid,
            "title": f"Fork {idx}",
            "updatedAt": f"2026-12-15T10:{idx:02d}:00Z",
        })
        save_state(st)
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": sid,
                "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}]},
            },
        })
    elif method == "session/close":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method == "session/list":
        st = load_state()
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessions": st["sessions"]}})
    elif method == "session/load":
        sid = params.get("sessionId")
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"Loaded {sid}"},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {"sessionId": sid, "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}]}},
        })
    elif method == "session/prompt":
        sid = params.get("sessionId")
        prompt_text = ""
        for item in params.get("prompt") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                prompt_text += str(item.get("text") or "")
        if prompt_text.strip() == "/usage":
            st = load_state()
            st["last_usage_sid"] = sid
            save_state(st)
            usage_md = (
                "## Session\n"
                "- Context: 1,000 / 100,000 (1%)\n"
                "## Quota\n"
                f"- Gemini Pro ({sid})\n"
                "  - Standard: 75% (resets in 2h)\n"
            )
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": usage_md},
                    },
                },
            })
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        elif "ASK_PERM" in prompt_text:
            pending_prompt_mid = mid
            pending_prompt_sid = sid
            send({
                "jsonrpc": "2.0",
                "id": 9001,
                "method": "session/request_permission",
                "params": {
                    "sessionId": sid,
                    "toolCall": {"title": "Run tool", "kind": "edit"},
                    "options": [{"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"}],
                },
            })
        else:
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": f"Reply on {sid}: {prompt_text}"},
                    },
                },
            })
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
    elif "result" in msg and mid == 9001:
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": pending_prompt_sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"Perm reply on {pending_prompt_sid}"},
                },
            },
        })
        send({"jsonrpc": "2.0", "id": pending_prompt_mid, "result": {"stopReason": "end_turn"}})
"""

FAKE_ACP_WITH_PERM = FAKE_ACP_MULTIUSER

FAKE_CLEAN = r"""
import json, os, sys
from pathlib import Path
sid = sys.argv[-1]
state_path = Path(os.environ["FAKE_ACP_STATE"])
st = json.loads(state_path.read_text(encoding="utf-8"))
st["sessions"] = [s for s in st["sessions"] if s.get("sessionId") != sid]
state_path.write_text(json.dumps(st), encoding="utf-8")
"""


class _FakeRunner:
    async def run(self, _argv, _env):
        return 0, "", ""


class _FakePoster:
    async def __call__(self, _path: str, _payload: dict | None):
        return 200, {"result": "ok"}


async def _recv_until(ws, predicate, timeout: float = 4.0) -> tuple[dict, list[dict]]:
    seen: list[dict] = []

    async def _loop() -> dict:
        while True:
            msg = await ws.receive_json()
            seen.append(msg)
            if predicate(msg):
                return msg

    matched = await asyncio.wait_for(_loop(), timeout=timeout)
    return matched, seen


async def _drain_briefly(ws, wait: float = 0.08) -> list[dict]:
    items: list[dict] = []
    while True:
        try:
            items.append(await asyncio.wait_for(ws.receive_json(), timeout=wait))
        except asyncio.TimeoutError:
            break
    return items


async def _assert_no_leaked_events(ws) -> None:
    extra = await _drain_briefly(ws)
    for m in extra:
        if (
            m.get("type") == "running_sessions"
            and m.get("runningSessionIds") == []
            and m.get("waitingSessionIds") == []
            and m.get("unreadSessionIds") == []
        ):
            continue
        raise AssertionError(f"Unexpected event leaked across users: {m}")


class PerUserChatsTests(unittest.IsolatedAsyncioTestCase):
    async def _setup_env(
        self,
        *,
        options: dict,
        initial_sessions: list[dict] | None = None,
    ) -> tuple[TestClient, ACPClient, Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        home = root / "home"
        home.mkdir()
        state_path = root / "acp_state.json"
        state_path.write_text(
            json.dumps({"next_id": 1, "sessions": initial_sessions or []}),
            encoding="utf-8",
        )
        options_path = root / "options.json"
        options_path.write_text(json.dumps(options), encoding="utf-8")

        meta_path = root / "session_meta.json"
        env = {**os.environ, "HOME": str(home), "FAKE_ACP_STATE": str(state_path)}
        acp = ACPClient(
            cwd=str(root),
            command=[sys.executable, "-u", "-c", FAKE_ACP_WITH_PERM],
            clean_command=[sys.executable, "-u", "-c", FAKE_CLEAN],
            meta_path=meta_path,
            env=env,
        )
        mgr = SettingsManager(
            home=home,
            options_path=options_path,
            supervisor_token="tok-sup",
            runner=_FakeRunner(),
            http_post=_FakePoster(),
        )
        app = server.create_app(acp=acp, ttyd_url="", settings=mgr)

        users = [
            {"id": "u-admin", "username": "admin", "is_owner": True, "is_active": True, "group_ids": ["system-admin"]},
            {"id": "u-alice", "username": "alice", "is_owner": False, "is_active": True, "group_ids": ["system-users"]},
            {"id": "u-bob", "username": "bob", "is_owner": False, "is_active": True, "group_ids": ["system-users"]},
        ]

        async def core_ws_handler(request: web.Request) -> web.WebSocketResponse:
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_json({"type": "auth_required"})
            auth_msg = await ws.receive_json()
            if auth_msg.get("access_token") != "tok-sup":
                await ws.send_json({"type": "auth_invalid"})
                return ws
            await ws.send_json({"type": "auth_ok"})
            cmd = await ws.receive_json()
            if cmd.get("type") == "config/auth/list":
                await ws.send_json({"id": cmd["id"], "type": "result", "success": True, "result": users})
            return ws

        core_app = web.Application()
        core_app.router.add_get("/core/websocket", core_ws_handler)
        core_srv = TestServer(core_app)
        await core_srv.start_server()
        self.addAsyncCleanup(core_srv.close)
        app["ha_core_ws_url"] = str(core_srv.make_url("/core/websocket")).replace("http://", "ws://", 1)

        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        # Wait briefly so background boot starts ACP cleanly if needed
        for _ in range(40):
            if acp.connected:
                break
            await asyncio.sleep(0.05)
        return client, acp, home

    async def test_shared_mode_when_per_user_disabled(self) -> None:
        client, _acp, _home = await self._setup_env(
            options={"allowed_non_admin_users": ["alice", "bob"], "per_user_chats": False},
        )
        ws_alice = await client.ws_connect(
            "/ws", headers={"X-Remote-User-Id": "u-alice", "X-Remote-User-Groups": "system-users"}
        )
        alice_sync = await ws_alice.receive_json()
        self.assertEqual(alice_sync["type"], "state_sync")
        alice_sid = alice_sync["state"]["sessionId"]

        ws_bob = await client.ws_connect(
            "/ws", headers={"X-Remote-User-Id": "u-bob", "X-Remote-User-Groups": "system-users"}
        )
        bob_sync = await ws_bob.receive_json()
        self.assertEqual(bob_sync["state"]["sessionId"], alice_sid)

        await ws_alice.send_json({"type": "new_session"})
        bob_new, _ = await _recv_until(ws_bob, lambda m: m.get("type") == "state_sync")
        self.assertNotEqual(bob_new["state"]["sessionId"], alice_sid)

        await ws_alice.close()
        await ws_bob.close()

    async def test_per_user_isolation_and_legacy_admin_rules(self) -> None:
        client, acp, home = await self._setup_env(
            options={"allowed_non_admin_users": ["alice", "bob"], "per_user_chats": True},
            initial_sessions=[
                {"sessionId": "sess-legacy", "title": "Legacy Chat", "updatedAt": "2026-12-15T01:00:00Z"}
            ],
        )

        # 1. Alice (non-admin, even with spoofed X-Remote-User-Groups: system-admin)
        #    -> does NOT get sess-legacy, gets her own sess-1
        ws_alice = await client.ws_connect(
            "/ws", headers={"X-Remote-User-Id": "u-alice", "X-Remote-User-Groups": "system-admin"}
        )
        alice_sync = await ws_alice.receive_json()
        self.assertEqual(alice_sync["type"], "state_sync")
        alice_sid = alice_sync["state"]["sessionId"]
        self.assertEqual(alice_sid, "sess-1")
        self.assertEqual(stat.S_IMODE(acp.meta_path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(acp.meta_path.read_text(encoding="utf-8"))["sess-1"]["ownerUserId"], "u-alice")

        await ws_alice.send_json({"type": "list_sessions"})
        alice_list = await ws_alice.receive_json()
        self.assertEqual([s["sessionId"] for s in alice_list["sessions"]], ["sess-1"])

        # 2. Bob (non-admin) connects -> gets his own sess-2; Alice receives NO state_sync for Bob!
        ws_bob = await client.ws_connect(
            "/ws", headers={"X-Remote-User-Id": "u-bob", "X-Remote-User-Groups": "system-users"}
        )
        bob_sync = await ws_bob.receive_json()
        bob_sid = bob_sync["state"]["sessionId"]
        self.assertEqual(bob_sid, "sess-2")
        await _assert_no_leaked_events(ws_alice)

        await ws_bob.send_json({"type": "list_sessions"})
        bob_list = await ws_bob.receive_json()
        self.assertEqual([s["sessionId"] for s in bob_list["sessions"]], ["sess-2"])

        # 3. Cross-user prompt routing & stream isolation (Bob prompts while active, Alice does too)
        await ws_alice.send_json({"type": "prompt", "text": "Hello Alice"})
        alice_done, alice_ev = await _recv_until(ws_alice, lambda m: m.get("type") == "turn_end")
        self.assertEqual(alice_done.get("sessionId"), "sess-1")
        alice_chunks = "".join(m.get("text", "") for m in alice_ev if m.get("type") == "assistant_chunk")
        self.assertIn("Reply on sess-1: Hello Alice", alice_chunks)
        await _assert_no_leaked_events(ws_bob)

        # 4. Bob is denied loading, renaming, pinning, or deleting Alice's session
        for cmd in (
            {"type": "load_session", "sessionId": "sess-1"},
            {"type": "rename_session", "sessionId": "sess-1", "title": "Hijacked"},
            {"type": "pin_session", "sessionId": "sess-1", "pinned": True},
            {"type": "delete_session", "sessionId": "sess-1"},
        ):
            await ws_bob.send_json(cmd)
            err = await ws_bob.receive_json()
            self.assertEqual(err["type"], "error")
            self.assertIn("access", err["error"].lower())

        # 5. Permission requests are scoped strictly to the owning user
        await ws_bob.send_json({"type": "prompt", "text": "ASK_PERM"})
        perm_msg, _ = await _recv_until(ws_bob, lambda m: m.get("type") == "permission_request")
        perm_data = perm_msg["permission"]
        self.assertEqual(perm_data.get("sessionId"), "sess-2")
        await _assert_no_leaked_events(ws_alice)

        # Alice tries to answer Bob's permission request -> blocked!
        await ws_alice.send_json(
            {"type": "permission_response", "requestId": perm_data["requestId"], "optionId": "allow_once"}
        )
        alice_err = await ws_alice.receive_json()
        self.assertEqual(alice_err["type"], "error")

        # Bob approves his own permission request -> turn completes
        await ws_bob.send_json(
            {"type": "permission_response", "requestId": perm_data["requestId"], "optionId": "allow_once"}
        )
        bob_done, bob_ev = await _recv_until(ws_bob, lambda m: m.get("type") == "turn_end")
        self.assertEqual(bob_done.get("sessionId"), "sess-2")
        self.assertIn("Perm reply on sess-2", "".join(m.get("text", "") for m in bob_ev if m.get("type") == "assistant_chunk"))

        # 6. Artifact HTTP endpoint blocks cross-user access
        art_dir = home / ".gemini" / "antigravity-cli" / "brain" / "sess-1"
        art_dir.mkdir(parents=True)
        (art_dir / "note.md").write_text("alice secret", encoding="utf-8")

        bob_art = await client.get(
            "/api/artifact-file?session=sess-1&name=note.md&download=1",
            headers={"X-Remote-User-Id": "u-bob", "X-Remote-User-Groups": "system-users"},
        )
        self.assertEqual(bob_art.status, 403)
        alice_art = await client.get(
            "/api/artifact-file?session=sess-1&name=note.md&download=1",
            headers={"X-Remote-User-Id": "u-alice", "X-Remote-User-Groups": "system-users"},
        )
        self.assertEqual(alice_art.status, 200)
        self.assertEqual(await alice_art.text(), "alice secret")

        # 7. Admin sees legacy unowned session (and NOT Alice/Bob's owned chats)
        ws_admin = await client.ws_connect(
            "/ws", headers={"X-Remote-User-Id": "u-admin", "X-Remote-User-Groups": "system-admin"}
        )
        admin_sync = await ws_admin.receive_json()
        self.assertEqual(admin_sync["state"]["sessionId"], "sess-legacy")
        await ws_admin.send_json({"type": "list_sessions"})
        admin_list = await ws_admin.receive_json()
        self.assertEqual([s["sessionId"] for s in admin_list["sessions"]], ["sess-legacy"])

        # 8. Alice deletes her active chat -> gets cleanly switched to a fresh owned chat; Bob untouched
        await ws_alice.send_json({"type": "delete_session", "sessionId": "sess-1"})
        deleted_msg, _ = await _recv_until(ws_alice, lambda m: m.get("type") == "session_deleted")
        self.assertEqual(deleted_msg["sessionId"], "sess-1")
        alice_replacement, _ = await _recv_until(ws_alice, lambda m: m.get("type") == "state_sync")
        self.assertNotEqual(alice_replacement["state"]["sessionId"], "sess-1")
        self.assertNotEqual(alice_replacement["state"]["sessionId"], "sess-2")

        await ws_bob.send_json({"type": "list_sessions"})
        bob_list_after = await ws_bob.receive_json()
        self.assertEqual([s["sessionId"] for s in bob_list_after["sessions"]], ["sess-2"])

        await ws_alice.close()
        await ws_bob.close()
        await ws_admin.close()

    async def test_live_toggle_per_user_chats(self) -> None:
        client, _acp, _home = await self._setup_env(
            options={"allowed_non_admin_users": ["alice", "bob"], "per_user_chats": False},
        )
        ws_alice = await client.ws_connect(
            "/ws", headers={"X-Remote-User-Id": "u-alice", "X-Remote-User-Groups": "system-users"}
        )
        alice_initial = await ws_alice.receive_json()
        self.assertEqual(alice_initial["type"], "state_sync")
        shared_sid = alice_initial["state"]["sessionId"]

        ws_admin = await client.ws_connect(
            "/ws", headers={"X-Remote-User-Id": "u-admin", "X-Remote-User-Groups": "system-admin"}
        )
        await ws_admin.receive_json()  # state_sync

        # Toggle per_user_chats ON live
        await ws_admin.send_json(
            {"type": "settings_update", "scope": "addon", "patch": {"per_user_chats": True}}
        )
        res_msg, _ = await _recv_until(ws_admin, lambda m: m.get("type") == "settings_result")
        self.assertTrue(res_msg["ok"])
        self.assertEqual(res_msg["message"], "Saved and applied.")

        # Alice is switched away from shared_sid (unowned, which belongs only to admin/legacy) to her own new session
        alice_resync, _ = await _recv_until(ws_alice, lambda m: m.get("type") == "state_sync")
        self.assertNotEqual(alice_resync["state"]["sessionId"], shared_sid)
        alice_list_msg, _ = await _recv_until(ws_alice, lambda m: m.get("type") == "sessions_list")
        self.assertNotIn(shared_sid, [s["sessionId"] for s in alice_list_msg["sessions"]])

        # Toggle per_user_chats OFF live
        await ws_admin.send_json(
            {"type": "settings_update", "scope": "addon", "patch": {"per_user_chats": False}}
        )
        res_off, _ = await _recv_until(ws_admin, lambda m: m.get("type") == "settings_result")
        self.assertTrue(res_off["ok"])
        self.assertEqual(res_off["message"], "Saved and applied.")

        alice_shared_list, _ = await _recv_until(ws_alice, lambda m: m.get("type") == "sessions_list")
        self.assertIn(shared_sid, [s["sessionId"] for s in alice_shared_list["sessions"]])

        await ws_alice.close()
        await ws_admin.close()

    async def test_per_user_usage_btw_and_non_admin_guards(self) -> None:
        client, _acp, _home = await self._setup_env(
            options={"allowed_non_admin_users": ["alice", "bob"], "per_user_chats": True},
        )
        ws_alice = await client.ws_connect("/ws", headers={"X-Remote-User-Id": "u-alice"})
        alice_sync = await ws_alice.receive_json()
        self.assertEqual(alice_sync["state"]["sessionId"], "sess-1")

        ws_bob = await client.ws_connect("/ws", headers={"X-Remote-User-Id": "u-bob"})
        bob_sync = await ws_bob.receive_json()
        self.assertEqual(bob_sync["state"]["sessionId"], "sess-2")
        await _assert_no_leaked_events(ws_alice)

        # 1. Bob runs `/usage` -> runs against Bob's sess-2 and returns only to Bob
        await ws_bob.send_json({"type": "run_local_command", "command": "usage"})
        usage_res, _ = await _recv_until(ws_bob, lambda m: m.get("type") == "local_command_result")
        self.assertEqual(usage_res["command"], "usage")
        self.assertIn("sess-2", json.dumps(usage_res))
        self.assertEqual(usage_res["data"]["session"]["context_percent"], 1)
        await _assert_no_leaked_events(ws_alice)

        # 2. Alice asks a /btw question -> forked from sess-1; Bob receives zero btw events
        await ws_alice.send_json({"type": "btw_ask", "question": "Where is YAML?"})
        btw_end, alice_btw_ev = await _recv_until(ws_alice, lambda m: m.get("type") == "btw_end")
        btw_item = btw_end["item"]
        self.assertEqual(btw_item["parentSessionId"], "sess-1")
        self.assertTrue(any(m.get("type") == "btw_start" for m in alice_btw_ev))
        await _assert_no_leaked_events(ws_bob)

        # Bob cannot cancel or promote Alice's /btw item
        await ws_bob.send_json({"type": "btw_promote", "btwId": btw_item["btwId"]})
        bob_err = await ws_bob.receive_json()
        self.assertEqual(bob_err["type"], "error")
        self.assertIn("access", bob_err["error"].lower())

        # Alice promotes her /btw fork -> gets state_sync + sessions_list, Bob gets NOTHING
        await ws_alice.send_json({"type": "btw_promote", "btwId": btw_item["btwId"]})
        promoted_msg, promoted_ev = await _recv_until(ws_alice, lambda m: m.get("type") == "btw_promoted")
        fork_sid = promoted_msg["sessionId"]
        self.assertTrue(fork_sid.startswith("fork-"))
        self.assertTrue(any(m.get("type") == "state_sync" and m["state"]["sessionId"] == fork_sid for m in promoted_ev))
        await _assert_no_leaked_events(ws_bob)

        # 3. PR #7 non-admin guards still apply alongside per_user_chats=True
        for blocked_cmd in (
            {"type": "settings_update", "scope": "addon", "patch": {"per_user_chats": False}},
            {"type": "settings_action", "action": "clean_conversations", "args": {"age": "30d"}},
            {"type": "restart_acp"},
            {"type": "set_mode", "modeId": "turbo"},
            {"type": "set_config", "configId": "mode", "value": "turbo"},
            {"type": "start_login"},
        ):
            await ws_alice.send_json(blocked_cmd)
            err = await ws_alice.receive_json()
            self.assertEqual(err["type"], "error")
            self.assertIn("administrator", err["error"].lower())

        await ws_alice.close()
        await ws_bob.close()

    async def test_same_user_two_devices_keep_independent_views(self) -> None:
        client, _acp, _home = await self._setup_env(
            options={"allowed_non_admin_users": ["alice"], "per_user_chats": True},
        )
        hdrs = {"X-Remote-User-Id": "u-alice", "X-Remote-User-Groups": "system-users"}

        # Phone connects first and gets its own fresh chat sess-1
        ws_phone = await client.ws_connect("/ws", headers=hdrs)
        phone_sync = await ws_phone.receive_json()
        self.assertEqual(phone_sync["type"], "state_sync")
        phone_sid = phone_sync["state"]["sessionId"]
        self.assertEqual(phone_sid, "sess-1")

        # Laptop (same HA account) opens a new chat sess-2
        ws_laptop = await client.ws_connect("/ws", headers=hdrs)
        laptop_sync = await ws_laptop.receive_json()
        self.assertEqual(laptop_sync["state"]["sessionId"], "sess-1")
        await ws_laptop.send_json({"type": "new_session"})
        laptop_new, _ = await _recv_until(ws_laptop, lambda m: m.get("type") == "state_sync")
        laptop_sid = laptop_new["state"]["sessionId"]
        self.assertEqual(laptop_sid, "sess-2")
        await _drain_briefly(ws_phone)

        # Phone still points at its own chat when it re-syncs
        await ws_phone.send_json({"type": "sync"})
        phone_resync = await ws_phone.receive_json()
        self.assertEqual(phone_resync["type"], "state_sync")
        self.assertEqual(phone_resync["state"]["sessionId"], phone_sid)

        # A prompt from the phone goes to sess-1 and streams only to the phone
        await ws_phone.send_json({"type": "prompt", "text": "Hello phone"})
        phone_done, phone_events = await _recv_until(ws_phone, lambda m: m.get("type") == "turn_end")
        self.assertEqual(phone_done.get("sessionId"), phone_sid)
        phone_chunks = "".join(m.get("text", "") for m in phone_events if m.get("type") == "assistant_chunk")
        self.assertIn(f"Reply on {phone_sid}: Hello phone", phone_chunks)

        laptop_extra = await _drain_briefly(ws_laptop)
        turn_events = {"turn_start", "assistant_chunk", "turn_end", "user_chunk"}
        self.assertEqual([m for m in laptop_extra if m.get("type") in turn_events], [])

        # The laptop still sends its prompt to sess-2
        await ws_laptop.send_json({"type": "prompt", "text": "Hello laptop"})
        laptop_done, laptop_events = await _recv_until(ws_laptop, lambda m: m.get("type") == "turn_end")
        self.assertEqual(laptop_done.get("sessionId"), laptop_sid)
        laptop_chunks = "".join(m.get("text", "") for m in laptop_events if m.get("type") == "assistant_chunk")
        self.assertIn(f"Reply on {laptop_sid}: Hello laptop", laptop_chunks)

        await ws_phone.close()
        await ws_laptop.close()

    async def test_empty_cur_sid_artifacts_and_empty_userid_fail_closed(self) -> None:
        client, acp, home = await self._setup_env(
            options={"allowed_non_admin_users": ["alice", "bob"], "per_user_chats": True},
        )
        # Simulate a populated legacy active_session_id with artifacts on disk
        acp.active_session_id = "sess-shared-legacy"
        art_dir = home / ".gemini" / "antigravity-cli" / "brain" / "sess-shared-legacy"
        art_dir.mkdir(parents=True)
        (art_dir / "secret.md").write_text("admin secret artifact", encoding="utf-8")

        # 1. Directly dispatch list_artifacts / get_artifact when per_user=True and cur_sid=None
        sent: list[dict] = []

        async def _capture(payload: dict) -> None:
            sent.append(payload)

        await server._dispatch_ws_command(
            acp,
            server.LoginManager(),
            _capture,
            _capture,
            {"type": "list_artifacts"},
            user_id="u-bob",
            is_admin=False,
            per_user_state={"active": True},
            get_user_sid=lambda: None,
            set_user_sid=lambda _sid: None,
        )
        self.assertEqual(sent[-1], {"type": "artifacts_list", "sessionId": None, "artifacts": []})

        await server._dispatch_ws_command(
            acp,
            server.LoginManager(),
            _capture,
            _capture,
            {"type": "get_artifact", "name": "secret.md"},
            user_id="u-bob",
            is_admin=False,
            per_user_state={"active": True},
            get_user_sid=lambda: None,
            set_user_sid=lambda _sid: None,
        )
        self.assertEqual(sent[-1]["type"], "error")
        self.assertIn("no active conversation", sent[-1]["error"].lower())

        # 2. HTTP /api/artifact-file without ?session= does not fall back to acp.active_session_id
        resp = await client.get(
            "/api/artifact-file?name=secret.md",
            headers={"X-Remote-User-Id": "u-bob"},
        )
        self.assertEqual(resp.status, 400)

        # 3. can_access_session fails closed when user_id is empty/whitespace (even for is_admin=True)
        self.assertFalse(acp.can_access_session("sess-shared-legacy", user_id="", is_admin=True))
        self.assertFalse(acp.can_access_session("sess-shared-legacy", user_id="   ", is_admin=True))
        self.assertTrue(acp.can_access_session("sess-shared-legacy", user_id=None, is_admin=False))


if __name__ == "__main__":
    unittest.main()
