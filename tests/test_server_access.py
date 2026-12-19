"""Tests for Ingress per-user allowlist & admin access control in server.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp import WSMsgType, web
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
        self.active_session_id = "s-1"
        self.notifier = None
        self.restarted = 0
        self.modes_set: list[str] = []
        self.configs_set: list[tuple[str, str]] = []
        self.session_permissions: list[tuple[str, str | None, str | None]] = []
        self.access_checks: list[tuple[str, str | None, bool]] = []
        self.chat_rules = {"edits": None, "shell": None}
        self._view_checker = None
        self.restriction_getter = None

    def subscribe(self, _cb, **_kw):
        return lambda: None

    def set_view_checker(self, checker) -> None:
        self._view_checker = checker

    def set_model_restrictions(self, getter) -> None:
        self.restriction_getter = getter

    def check_model_allowed(self, user_id, is_admin, model_ref) -> bool:
        if is_admin:
            return True
        if model_ref in ("default", "ha-safe", "stub/text#low"):
            return True
        return False

    def allowed_models(self, user_id, is_admin):
        if is_admin:
            return None
        return ["stub/text#low"]

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def new_session(self, **_kwargs) -> dict:
        return {}

    async def restart(self) -> None:
        self.restarted += 1

    async def set_mode(self, mode_id: str, **kwargs) -> None:
        self.modes_set.append(mode_id)

    async def set_config_option(self, config_id: str, value: str, **kwargs) -> None:
        self.configs_set.append((config_id, value))

    async def set_session_permissions(
        self, session_id: str, edits: str | None, shell: str | None
    ) -> dict:
        self.session_permissions.append((session_id, edits, shell))
        self.chat_rules = {"edits": edits, "shell": shell}
        return dict(self.chat_rules)

    def require_session_access(self, session_id: str, *, user_id=None, is_admin=True) -> None:
        self.access_checks.append((session_id, user_id, is_admin))

    def snapshot(self, **kwargs) -> dict:
        return {
            "connected": True,
            "workingDir": self.cwd,
            "sessionId": kwargs.get("session_id") or self.active_session_id,
            "sessions": [],
            "messages": [],
            "chatRules": dict(self.chat_rules),
        }


class FakePoster:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict | None]] = []

    async def __call__(self, path: str, payload: dict | None):
        self.calls.append((path, payload))
        return 200, {"result": "ok"}


class IngressAccessControlTests(unittest.IsolatedAsyncioTestCase):
    async def _make_env(
        self,
        options: dict,
        *,
        users: list[dict] | None = None,
        supervisor_token: str = "tok-sup",
        with_core_ws: bool = True,
        with_ttyd: bool = False,
    ) -> tuple[TestClient, web.Application, FakeOCClient, SettingsManager, Path, list[dict]]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        options_path = Path(tmp.name) / "options.json"
        options_path.write_text(json.dumps(options), encoding="utf-8")

        user_list: list[dict] = (
            users
            if users is not None
            else [
                {"id": "u-owner", "username": "owner", "is_owner": True, "is_active": True, "group_ids": []},
                {"id": "u-admin", "username": "adminuser", "is_owner": False, "is_active": True, "group_ids": ["system-admin"]},
                {"id": "u-alice", "username": "alice", "is_owner": False, "is_active": True, "group_ids": ["system-users"]},
                {"id": "u-guest", "username": "guest", "is_owner": False, "is_active": True, "group_ids": ["system-users"]},
                {"id": "u-inactive", "username": "inactive", "is_owner": True, "is_active": False, "group_ids": ["system-admin"]},
            ]
        )

        ttyd_url = ""
        if with_ttyd:
            async def ttyd_ws_handler(request: web.Request) -> web.WebSocketResponse:
                ws = web.WebSocketResponse(protocols=("tty",))
                await ws.prepare(request)
                async for m in ws:
                    if m.type == WSMsgType.TEXT:
                        await ws.send_str(f"echo:{m.data}")
                return ws

            ttyd_app = web.Application()
            ttyd_app.router.add_get("/", ttyd_ws_handler)
            ttyd_srv = TestServer(ttyd_app)
            await ttyd_srv.start_server()
            self.addAsyncCleanup(ttyd_srv.close)
            ttyd_url = str(ttyd_srv.make_url(""))

        fake_acp = FakeOCClient()
        mgr = SettingsManager(
            options_path=options_path,
            config_path=Path(tmp.name) / "opencode.json",
            model_restrictions_path=Path(tmp.name) / "model_restrictions.json",
            supervisor_token=supervisor_token,
            http_post=FakePoster(),
        )
        app = server.create_app(acp=fake_acp, ttyd_url=ttyd_url, settings=mgr)

        if with_core_ws:
            async def core_ws_handler(request: web.Request) -> web.WebSocketResponse:
                ws = web.WebSocketResponse()
                await ws.prepare(request)
                await ws.send_json({"type": "auth_required"})
                auth_msg = await ws.receive_json()
                if auth_msg.get("access_token") != supervisor_token:
                    await ws.send_json({"type": "auth_invalid"})
                    return ws
                await ws.send_json({"type": "auth_ok"})
                cmd = await ws.receive_json()
                if cmd.get("type") == "config/auth/list":
                    await ws.send_json({"id": cmd["id"], "type": "result", "success": True, "result": user_list})
                return ws

            core_app = web.Application()
            core_app.router.add_get("/core/websocket", core_ws_handler)
            core_srv = TestServer(core_app)
            await core_srv.start_server()
            self.addAsyncCleanup(core_srv.close)
            app["ha_core_ws_url"] = str(core_srv.make_url("/core/websocket")).replace("http://", "ws://", 1)
        else:
            app["ha_core_ws_url"] = "ws://127.0.0.1:9/unreachable"

        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client, app, fake_acp, mgr, options_path, user_list

    async def test_blocks_non_admins_by_default_and_ignores_spoofed_groups_header(self) -> None:
        client, _, _, _, _, _ = await self._make_env({})

        # /api/health remains open for container/Supervisor probes
        health = await client.get("/api/health")
        self.assertEqual(health.status, 200)

        # Spoofing X-Remote-User-Groups or X-Remote-User-Name MUST NOT bypass Core auth verification
        for path in ("/", "/static/style.css", "/terminal"):
            spoofed = await client.get(
                path,
                headers={
                    "X-Remote-User-Id": "u-guest",
                    "X-Remote-User-Groups": "system-admin",
                    "X-Remote-User-Name": "adminuser",
                },
            )
            self.assertEqual(spoofed.status, 403, f"Expected spoofed groups header to be blocked on {path}")

        ws_spoof = await client.get(
            "/ws",
            headers={
                "X-Remote-User-Id": "u-guest",
                "X-Remote-User-Groups": "system-admin",
                "Accept": "application/json",
            },
        )
        self.assertEqual(ws_spoof.status, 403)

        # Missing header & inactive/unknown users fail closed
        for hdrs in ({}, {"X-Remote-User-Id": "u-missing"}, {"X-Remote-User-Id": "u-inactive"}):
            self.assertEqual((await client.get("/", headers=hdrs)).status, 403)

        # Real owner & real system-admin are allowed
        self.assertEqual((await client.get("/", headers={"X-Remote-User-Id": "u-owner"})).status, 200)
        self.assertEqual((await client.get("/", headers={"X-Remote-User-Id": "u-admin"})).status, 200)

    async def test_fails_closed_when_ha_core_unreachable(self) -> None:
        client, _, _, _, _, _ = await self._make_env({}, with_core_ws=False)
        resp = await client.get("/", headers={"X-Remote-User-Id": "u-admin"})
        self.assertEqual(resp.status, 403)

    async def test_explicit_allowlist_matches_exact_username_or_id_and_blocks_others(self) -> None:
        client, _, _, _, _, _ = await self._make_env({"allowed_non_admin_users": ["alice"]})

        # Alice (username match via HA Core config/auth/list) can access UI and WS
        self.assertEqual((await client.get("/", headers={"X-Remote-User-Id": "u-alice"})).status, 200)

        # Guest is NOT in the allowlist (even if spoofing X-Remote-User-Name: alice)
        self.assertEqual(
            (
                await client.get(
                    "/",
                    headers={"X-Remote-User-Id": "u-guest", "X-Remote-User-Name": "alice"},
                )
            ).status,
            403,
        )

        # Even allowlisted non-admins are blocked from /terminal (HTTP & WS)
        term_http = await client.get("/terminal", headers={"X-Remote-User-Id": "u-alice"})
        self.assertEqual(term_http.status, 403)
        term_ws = await client.get(
            "/terminal",
            headers={"X-Remote-User-Id": "u-alice", "Accept": "application/json"},
        )
        self.assertEqual(term_ws.status, 403)

        # Exact user ID matching works too
        client_id, _, _, _, _, _ = await self._make_env({"allowed_non_admin_users": ["u-alice"]})
        self.assertEqual((await client_id.get("/", headers={"X-Remote-User-Id": "u-alice"})).status, 200)
        self.assertEqual((await client_id.get("/", headers={"X-Remote-User-Id": "u-guest"})).status, 403)

    async def test_non_admin_ws_high_risk_commands_are_blocked(self) -> None:
        client, _, acp, mgr, _, _ = await self._make_env({"allowed_non_admin_users": ["alice"]})
        ws = await client.ws_connect("/ws", headers={"X-Remote-User-Id": "u-alice"})
        sync_msg = await ws.receive_json()
        self.assertEqual(sync_msg["type"], "state_sync")
        self.assertIs(sync_msg["state"]["isAdmin"], False)

        # High-risk commands must be rejected and never reach backend handlers
        blocked_cmds = [
            {"type": "settings_update", "scope": "addon", "patch": {"ha_mcp": False}},
            {"type": "settings_update", "scope": "opencode", "patch": {"snapshots": False}},
            {"type": "settings_update", "scope": "custom_providers", "patch": {}},
            {"type": "settings_action", "action": "remote_start"},
            {"type": "settings_action", "action": "ha_check", "args": {}},
            {"type": "settings_action", "action": "backup_create", "args": {}},
            {"type": "restart_acp"},
            {"type": "start_login"},
            {"type": "providers_list"},
            {"type": "automations_list"},
            {"type": "automation_create", "name": "Daily", "trigger": {"type": "cron", "cron": "0 9 * * *"}, "prompt": "Summarize"},
            {"type": "automation_update", "id": "aut_1", "name": "Renamed"},
            {"type": "automation_delete", "id": "aut_1"},
            {"type": "automation_pause", "id": "aut_1"},
            {"type": "automation_resume", "id": "aut_1"},
            {"type": "submit_login_code", "code": "abc"},
            {"type": "cancel_login"},
            {"type": "set_mode", "modeId": "turbo"},
            {"type": "set_mode", "modeId": "TURBO"},
            {"type": "set_config", "configId": "mode", "value": "turbo"},
            {"type": "set_config", "configId": "MODE", "value": "TURBO"},
            {"type": "set_chat_rules", "edits": "allow", "shell": "allow"},
        ]
        for payload in blocked_cmds:
            await ws.send_json(payload)
            reply = await ws.receive_json()
            self.assertEqual(reply["type"], "error", f"Expected error for {payload}")
            self.assertIn("Administrator", reply["error"])

        self.assertEqual(acp.restarted, 0)
        self.assertEqual(acp.modes_set, [])
        self.assertEqual(acp.configs_set, [])
        self.assertEqual(acp.session_permissions, [])

        # Standard safe mode changes still work for allowed non-admins
        await ws.send_json({"type": "set_mode", "modeId": "default"})
        await ws.send_json({"type": "sync"})
        after_sync = await ws.receive_json()
        self.assertEqual(after_sync["type"], "state_sync")
        self.assertEqual(acp.modes_set, ["default"])

        # allowed_non_admin_users cannot be modified via WS even by an admin
        admin_ws = await client.ws_connect("/ws", headers={"X-Remote-User-Id": "u-admin"})
        admin_sync = await admin_ws.receive_json()
        self.assertIs(admin_sync["state"]["isAdmin"], True)
        await admin_ws.send_json(
            {"type": "settings_update", "scope": "addon", "patch": {"allowed_non_admin_users": ["guest"]}}
        )
        res = await admin_ws.receive_json()
        self.assertEqual(res["type"], "settings_result")
        self.assertFalse(res["ok"])
        self.assertIn("Home Assistant", res["message"])
        await admin_ws.receive_json()  # settings_state
        self.assertEqual(mgr.addon_options().get("allowed_non_admin_users"), ["alice"])

        await ws.close()
        await admin_ws.close()

    async def test_admin_can_set_chat_rules(self) -> None:
        client, _, acp, _, _, _ = await self._make_env({})
        ws = await client.ws_connect("/ws", headers={"X-Remote-User-Id": "u-admin"})
        sync_msg = await ws.receive_json()
        self.assertEqual(sync_msg["type"], "state_sync")
        self.assertIs(sync_msg["state"]["isAdmin"], True)

        await ws.send_json({"type": "set_chat_rules", "edits": "allow", "shell": "deny"})
        reply = await ws.receive_json()
        self.assertEqual(reply["type"], "state_sync")
        self.assertEqual(reply["state"]["chatRules"], {"edits": "allow", "shell": "deny"})
        self.assertEqual(acp.session_permissions[-1], ("s-1", "allow", "deny"))
        self.assertEqual(acp.access_checks[-1], ("s-1", None, True))

        await ws.send_json(
            {"type": "set_chat_rules", "sessionID": "s-2", "edits": None, "shell": None}
        )
        reply = await ws.receive_json()
        self.assertEqual(reply["type"], "state_sync")
        self.assertEqual(reply["state"]["chatRules"], {"edits": None, "shell": None})
        self.assertEqual(acp.session_permissions[-1], ("s-2", None, None))
        self.assertEqual(acp.access_checks[-1], ("s-2", None, True))
        await ws.close()

    async def test_revoking_access_closes_active_chat_and_terminal_websockets(self) -> None:
        client, app, _, _, options_path, users = await self._make_env(
            {"allowed_non_admin_users": ["alice"]},
            with_ttyd=True,
        )

        # Open non-admin /ws and admin /terminal WS
        alice_ws = await client.ws_connect("/ws", headers={"X-Remote-User-Id": "u-alice"})
        self.assertEqual((await alice_ws.receive_json())["type"], "state_sync")

        admin_term_ws = await client.ws_connect(
            "/terminal",
            protocols=("tty",),
            headers={"X-Remote-User-Id": "u-admin"},
        )
        await admin_term_ws.send_str("ping")
        self.assertEqual(await admin_term_ws.receive_str(), "echo:ping")

        # Remove Alice from options.json allowlist and demote u-admin in HA Core
        options_path.write_text(json.dumps({"allowed_non_admin_users": []}), encoding="utf-8")
        for u in users:
            if u["id"] == "u-admin":
                u["group_ids"] = ["system-users"]

        await app["enforce_access_policy"](force_refresh=True)

        closed_alice = await alice_ws.receive()
        self.assertEqual(closed_alice.type, WSMsgType.CLOSE)
        self.assertEqual(closed_alice.data, 4003)

        closed_term = await admin_term_ws.receive()
        self.assertEqual(closed_term.type, WSMsgType.CLOSE)
        self.assertEqual(closed_term.data, 4003)

        self.assertEqual((await client.get("/", headers={"X-Remote-User-Id": "u-alice"})).status, 403)
        self.assertEqual((await client.get("/terminal", headers={"X-Remote-User-Id": "u-admin"})).status, 403)


if __name__ == "__main__":
    unittest.main()
