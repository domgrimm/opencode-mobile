"""Tests for toggleable per-user chat isolation and per-user routing in server.py."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp import web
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
    """In-memory stand-in for OCClient covering the server-facing surface."""

    def __init__(self) -> None:
        self.cwd = "/workspace"
        self.connected = True
        self.agent_info = {"name": "OpenCode"}
        self.active_session_id: str | None = None
        self.env: dict[str, str] = {}
        self.notifier = None
        self._subscribers: list[dict] = []
        self._sessions: list[dict] = []
        self._states: dict[str, dict] = {}
        self._next = 1
        self._btw: dict[str, dict] = {}
        self._btw_next = 1
        self._pending_perms: dict[str, dict] = {}
        self._perm_next = 0
        self._view_checker = None
        self.artifact_files: dict[tuple[str, str], Path] = {}
        self.restarted = 0
        self.modes_set: list[str] = []
        self.configs_set: list[tuple[str, str]] = []
        self._restrictions = None

    # -- capabilities -----------------------------------------------------
    def subscribe(self, cb, *, session_getter=None, user_context=None):
        entry = {"cb": cb, "session_getter": session_getter, "user_context": user_context}
        self._subscribers.append(entry)

        def _unsub() -> None:
            if entry in self._subscribers:
                self._subscribers.remove(entry)

        return _unsub

    def set_view_checker(self, checker) -> None:
        self._view_checker = checker

    def _is_session_viewed(self, sid: str | None) -> bool:
        if not sid:
            return False
        if self._view_checker is not None:
            return bool(self._view_checker(sid))
        return sid == self.active_session_id

    def set_model_restrictions(self, getter) -> None:
        self._restrictions = getter

    def check_model_allowed(self, user_id, is_admin, model_ref) -> bool:
        return True

    def allowed_models(self, user_id, is_admin):
        return None if is_admin else []

    # -- session ownership ------------------------------------------------
    def session_owner(self, sid: str | None) -> str:
        if not sid:
            return ""
        return str((self._states.get(sid) or {}).get("owner") or "")

    def can_access_session(self, sid, *, user_id=None, is_admin=True) -> bool:
        if user_id is None:
            return True
        uid = (user_id or "").strip()
        if not uid or not sid:
            return False
        owner = self.session_owner(sid)
        if not owner:
            return bool(is_admin)
        return owner == uid

    def require_session_access(self, sid, *, user_id=None, is_admin=True) -> None:
        if not self.can_access_session(sid, user_id=user_id, is_admin=is_admin):
            raise PermissionError("You do not have access to this conversation")

    def has_session_state(self, sid: str | None) -> bool:
        return bool(sid and sid in self._states)

    def _add_session(self, sid: str, title: str, owner: str = "") -> None:
        st = {
            "sid": sid,
            "title": title,
            "owner": owner,
            "configOptions": [
                {"id": "model", "currentValue": "stub/text", "options": [{"value": "stub/text", "name": "Stub"}]},
                {"id": "mode", "currentValue": "default", "options": [{"value": "default", "name": "Default"}]},
            ],
            "timeline": [],
            "running": False,
        }
        self._states[sid] = st
        meta = {"sessionId": sid, "title": title, "updatedAt": "2026-12-15T10:00:00Z"}
        self._sessions = [s for s in self._sessions if s["sessionId"] != sid]
        self._sessions.insert(0, meta)

    async def _deliver(self, event: dict, session_id: str | None = None) -> None:
        event.setdefault("sessionId", session_id)
        for sub in list(self._subscribers):
            getter = sub.get("session_getter")
            if getter is not None and session_id is not None:
                try:
                    if getter() != session_id:
                        continue
                except Exception:
                    continue
            try:
                await sub["cb"](event)
            except Exception:
                pass

    def snapshot(self, *, session_id=None, user_id=None, is_admin=True) -> dict:
        if user_id is not None:
            target = session_id if session_id and self.can_access_session(session_id, user_id=user_id, is_admin=is_admin) else None
        else:
            target = session_id or self.active_session_id
        st = self._states.get(target) if target else None
        return {
            "connected": self.connected,
            "agentInfo": self.agent_info,
            "workingDir": self.cwd,
            "sessionId": target,
            "title": st["title"] if st else "New Chat",
            "configOptions": list(st["configOptions"]) if st else [],
            "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}]},
            "timeline": list(st["timeline"]) if st else [],
            "timelineOffset": 0,
            "timelineTotal": len(st["timeline"]) if st else 0,
            "pendingPermissions": [],
            "queuedPrompts": [],
            "btwItems": [],
            "isRunning": bool(st and st["running"]),
        }

    async def start(self) -> None:
        self.connected = True

    async def stop(self) -> None:
        self.connected = False

    async def restart(self) -> None:
        self.restarted += 1

    def _sessions_for(self, user_id, is_admin) -> list[dict]:
        if user_id is None:
            return list(self._sessions)
        return [s for s in self._sessions if self.can_access_session(s["sessionId"], user_id=user_id, is_admin=is_admin)]

    async def list_sessions(self, *, user_id=None, is_admin=True) -> list[dict]:
        return [dict(s) for s in self._sessions_for(user_id, is_admin)]

    async def new_session(self, mode_id=None, *, user_id=None, is_admin=True) -> dict:
        uid = (user_id or "").strip()
        if user_id is not None and not uid:
            raise PermissionError("User identity is required")
        sid = f"sess-{self._next}"
        self._next += 1
        self._add_session(sid, f"Chat {self._next - 1}", owner=uid)
        if user_id is None:
            self.active_session_id = sid
        snap = self.snapshot(session_id=sid, user_id=user_id, is_admin=is_admin)
        if user_id is None:
            await self._deliver({"type": "state_sync", "state": snap})
        return snap

    async def load_session(self, sid: str, title=None, *, user_id=None, is_admin=True) -> dict:
        self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        if sid not in self._states:
            self._add_session(sid, title or "Chat", owner="")
            if user_id is None:
                self.active_session_id = sid
        if user_id is None:
            self.active_session_id = sid
        return self.snapshot(session_id=sid, user_id=user_id, is_admin=is_admin)

    async def delete_session(self, sid: str, *, user_id=None, is_admin=True) -> list[dict]:
        self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        self._sessions = [s for s in self._sessions if s["sessionId"] != sid]
        self._states.pop(sid, None)
        if self.active_session_id == sid:
            self.active_session_id = None
        return self._sessions_for(user_id, is_admin)

    async def pin_session(self, sid: str, pinned=True, *, user_id=None, is_admin=True) -> list[dict]:
        self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        return self._sessions_for(user_id, is_admin)

    async def rename_session(self, sid: str, title="", *, user_id=None, is_admin=True) -> list[dict]:
        self.require_session_access(sid, user_id=user_id, is_admin=is_admin)
        for s in self._sessions:
            if s["sessionId"] == sid:
                s["title"] = title
        return self._sessions_for(user_id, is_admin)

    async def fork_session(self, *, session_id=None, message_id=None, title=None, user_id=None, is_admin=True):
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        sid = f"fork-{self._next}"
        self._next += 1
        self._add_session(sid, title or "Fork", owner=(user_id or "").strip())
        return {
            "sessionId": sid,
            "snapshot": self.snapshot(session_id=sid, user_id=user_id, is_admin=is_admin),
            "sessions": self._sessions_for(user_id, is_admin),
        }

    def get_older_history(self, before_offset: int, *, session_id=None, user_id=None, is_admin=True) -> dict:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        return {"items": [], "offset": 0, "total": 0}

    async def run_cli_info(self, command_name: str, *, session_id=None, user_id=None, is_admin=True) -> dict:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        return {
            "command": command_name,
            "data": {"session": {"context_percent": 1, "session": session_id}},
            "text": f"Session {session_id}",
        }

    async def send_prompt(self, text, images=None, attachments=None, *, session_id=None, user_id=None, is_admin=True) -> dict:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        st = self._states[session_id]
        st["timeline"].append({"type": "user", "text": text})
        if text == "ASK_PERM":
            self._perm_next += 1
            rid = f"perm-{self._perm_next}"
            self._pending_perms[rid] = {"sessionId": session_id, "user_id": user_id, "is_admin": is_admin}
            await self._deliver(
                {
                    "type": "permission_request",
                    "permission": {"requestId": rid, "sessionId": session_id, "title": "Run tool"},
                },
                session_id,
            )
            return {"ok": True}
        reply = f"Reply on {session_id}: {text}"
        st["timeline"].append({"type": "assistant", "text": reply})
        await self._deliver({"type": "turn_start", "sessionId": session_id}, session_id)
        await self._deliver(
            {"type": "assistant_chunk", "sessionId": session_id, "text": reply}, session_id
        )
        await self._deliver({"type": "turn_end", "sessionId": session_id}, session_id)
        return {"ok": True}

    def _perm_turn_reply(self, sid: str, text: str) -> asyncio.Task:
        async def _run() -> None:
            await self._deliver({"type": "assistant_chunk", "sessionId": sid, "text": text}, sid)
            await self._deliver({"type": "turn_end", "sessionId": sid}, sid)

        return asyncio.create_task(_run())

    async def respond_permission(self, request_id, option_id=None, cancelled=False, *, user_id=None, is_admin=True) -> bool:
        perm = self._pending_perms.get(request_id)
        if not perm:
            return False
        self.require_session_access(perm["sessionId"], user_id=user_id, is_admin=is_admin)
        self._pending_perms.pop(request_id, None)
        self._perm_turn_reply(perm["sessionId"], f"Perm reply on {perm['sessionId']}")
        return True

    async def remove_queued_prompt(self, item_id=None, *, session_id=None, user_id=None, is_admin=True) -> None:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)

    async def cancel_turn(self, *, session_id=None, user_id=None, is_admin=True) -> None:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)

    async def set_mode(self, mode_id: str, *, session_id=None, user_id=None, is_admin=True) -> None:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        self.modes_set.append(mode_id)

    async def set_config_option(self, config_id: str, value: str, *, session_id=None, user_id=None, is_admin=True) -> None:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        self.configs_set.append((config_id, value))

    async def start_btw(self, question: str, *, session_id=None, user_id=None, is_admin=True) -> None:
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        bid = f"btw-{self._btw_next}"
        self._btw_next += 1
        item = {"btwId": bid, "parentSessionId": session_id, "question": question, "owner": (user_id or "").strip()}
        self._btw[bid] = item
        await self._deliver({"type": "btw_start", "item": item}, session_id)
        await self._deliver({"type": "btw_end", "item": {**item, "answer": "42"}}, session_id)

    async def cancel_btw(self, btw_id=None, *, session_id=None, user_id=None, is_admin=True) -> None:
        item = self._btw.get(btw_id or "")
        if item:
            self.require_session_access(item["parentSessionId"], user_id=user_id, is_admin=is_admin)
            self._btw.pop(btw_id, None)

    async def promote_btw(self, btw_id: str, *, user_id=None, is_admin=True) -> dict:
        item = self._btw.get(btw_id)
        if not item:
            raise ValueError("Unknown /btw item")
        self.require_session_access(item["parentSessionId"], user_id=user_id, is_admin=is_admin)
        sid = f"fork-{self._next}"
        self._next += 1
        self._add_session(sid, "Promoted", owner=item.get("owner") or (user_id or "").strip())
        return {
            "sessionId": sid,
            "snapshot": self.snapshot(session_id=sid, user_id=user_id, is_admin=is_admin),
            "sessions": self._sessions_for(user_id, is_admin),
        }

    def list_artifacts(self, *, session_id=None, user_id=None, is_admin=True) -> dict:
        if user_id is not None and not session_id:
            return {"sessionId": None, "artifacts": []}
        if user_id is not None:
            self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        return {"sessionId": session_id, "artifacts": []}

    def read_artifact(self, *, name=None, session_id=None, user_id=None, is_admin=True) -> dict:
        if user_id is not None and not session_id:
            raise PermissionError("No active conversation")
        self.require_session_access(session_id, user_id=user_id, is_admin=is_admin)
        return {"name": name, "kind": "text", "content": "x"}

    def resolve_artifact_download(self, session_id: str, name: str):
        path = self.artifact_files[(session_id, name)]
        return path, name, "text/markdown"

    def resolve_artifact_image(self, session_id: str, name: str):
        path = self.artifact_files[(session_id, name)]
        return path, "text/markdown"


class FakePoster:
    async def __call__(self, _path: str, _payload: dict | None):
        return 200, {"result": "ok"}


async def _recv_until(ws, predicate, timeout: float = 8.0) -> tuple[dict, list[dict]]:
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
        if m.get("type") == "state_sync":
            continue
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
    ) -> tuple[TestClient, FakeOCClient, Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        options_path = root / "options.json"
        options_path.write_text(json.dumps(options), encoding="utf-8")

        client_fake = FakeOCClient()
        if initial_sessions:
            client_fake._sessions = [dict(s) for s in initial_sessions]
        mgr = SettingsManager(
            options_path=options_path,
            config_path=root / "opencode.json",
            model_restrictions_path=root / "model_restrictions.json",
            supervisor_token="tok-sup",
            http_post=FakePoster(),
        )
        app = server.create_app(acp=client_fake, ttyd_url="", settings=mgr)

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

        http = TestClient(TestServer(app))
        await http.start_server()
        self.addAsyncCleanup(http.close)
        for _ in range(40):
            if client_fake.connected and app.get("boot_task") and app["boot_task"].done():
                break
            await asyncio.sleep(0.02)
        return http, client_fake, root

    async def test_shared_mode_when_per_user_disabled(self) -> None:
        client, _fake, _root = await self._setup_env(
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
        client, fake, _root = await self._setup_env(
            options={"allowed_non_admin_users": ["alice", "bob"], "per_user_chats": True},
            initial_sessions=[
                {"sessionId": "sess-legacy", "title": "Legacy Chat", "updatedAt": "2026-12-15T01:00:00Z"}
            ],
        )
        fake._add_session("sess-legacy", "Legacy Chat", owner="")

        # 1. Alice (non-admin, even with spoofed X-Remote-User-Groups: system-admin)
        #    -> does NOT get sess-legacy, gets her own sess-1
        ws_alice = await client.ws_connect(
            "/ws", headers={"X-Remote-User-Id": "u-alice", "X-Remote-User-Groups": "system-admin"}
        )
        alice_sync = await ws_alice.receive_json()
        self.assertEqual(alice_sync["type"], "state_sync")
        alice_sid = alice_sync["state"]["sessionId"]
        self.assertEqual(alice_sid, "sess-1")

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

        # 3. Cross-user prompt routing & stream isolation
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
        art_file = _root / "note.md"
        art_file.write_text("alice secret", encoding="utf-8")
        fake.artifact_files[("sess-1", "note.md")] = art_file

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
        client, _fake, _root = await self._setup_env(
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

        await ws_alice.close()
        await ws_admin.close()

    async def test_per_user_usage_btw_and_non_admin_guards(self) -> None:
        client, _fake, _root = await self._setup_env(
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

        # 2. Alice asks a /btw question -> tied to sess-1; Bob receives zero btw events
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

        # Alice promotes her /btw -> gets state_sync + sessions_list, Bob gets NOTHING
        await ws_alice.send_json({"type": "btw_promote", "btwId": btw_item["btwId"]})
        promoted_msg, promoted_ev = await _recv_until(ws_alice, lambda m: m.get("type") == "btw_promoted")
        fork_sid = promoted_msg["sessionId"]
        self.assertTrue(fork_sid.startswith("fork-"))
        self.assertTrue(any(m.get("type") == "state_sync" and m["state"]["sessionId"] == fork_sid for m in promoted_ev))
        await _assert_no_leaked_events(ws_bob)

        # 3. Non-admin guards still apply alongside per_user_chats=True
        for blocked_cmd in (
            {"type": "settings_update", "scope": "addon", "patch": {"per_user_chats": False}},
            {"type": "settings_action", "action": "conversations_clean", "args": {"olderThan": "30d"}},
            {"type": "restart_acp"},
            {"type": "set_mode", "modeId": "turbo"},
            {"type": "set_config", "configId": "mode", "value": "turbo"},
            {"type": "start_login"},
            {"type": "providers_list"},
        ):
            await ws_alice.send_json(blocked_cmd)
            err = await ws_alice.receive_json()
            self.assertEqual(err["type"], "error")
            self.assertIn("administrator", err["error"].lower())

        await ws_alice.close()
        await ws_bob.close()

    async def test_same_user_two_devices_keep_independent_views(self) -> None:
        client, _fake, _root = await self._setup_env(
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
        client, fake, _root = await self._setup_env(
            options={"allowed_non_admin_users": ["alice", "bob"], "per_user_chats": True},
        )
        fake.active_session_id = "sess-shared-legacy"
        fake._add_session("sess-shared-legacy", "Legacy", owner="")

        sent: list[dict] = []

        async def _capture(payload: dict) -> None:
            sent.append(payload)

        login = server.ProviderLogin()
        await server._dispatch_ws_command(
            fake,
            login,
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
            fake,
            login,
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

        # HTTP /api/artifact-file without ?session= does not fall back to active_session_id
        resp = await client.get(
            "/api/artifact-file?name=secret.md",
            headers={"X-Remote-User-Id": "u-bob"},
        )
        self.assertEqual(resp.status, 400)

        # can_access_session fails closed when user_id is empty/whitespace (even for is_admin=True)
        self.assertFalse(fake.can_access_session("sess-shared-legacy", user_id="", is_admin=True))
        self.assertFalse(fake.can_access_session("sess-shared-legacy", user_id="   ", is_admin=True))
        self.assertTrue(fake.can_access_session("sess-shared-legacy", user_id=None, is_admin=False))


if __name__ == "__main__":
    unittest.main()
