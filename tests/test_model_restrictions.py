"""Tests for per-user model and effort restrictions (PLAN section 11.1)."""

from __future__ import annotations

import json
import stat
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
from app_integrations import AppIntegrationManager  # noqa: E402
from providers import ProviderLogin  # noqa: E402
from settings_manager import (  # noqa: E402
    SettingsError,
    SettingsManager,
    load_model_restrictions,
    save_model_restrictions,
)


class FakeRestrictionClient:
    """Adapter stand-in that, like OCClient, reads restrictions through the wired getter."""

    def __init__(self) -> None:
        self.cwd = "/homeassistant"
        self.connected = True
        self.agent_info = {"name": "OpenCode"}
        self.active_session_id = "sess-default"
        self.notifier = None
        self.default_model = "stub/default"
        self.getter = None
        self.configs_set: list[tuple[str, str]] = []
        self.modes_set: list[str] = []
        self.new_sessions: list[dict] = []

    def subscribe(self, _cb, **_kw):
        return lambda: None

    def set_model_restrictions(self, getter) -> None:
        self.getter = getter

    def _entries(self, user_id: str) -> list[str]:
        raw = self.getter(user_id) if callable(self.getter) else []
        return [str(e) for e in raw] if isinstance(raw, list) else []

    def allowed_models(self, user_id, is_admin):
        if is_admin:
            return None
        entries = self._entries(user_id or "")
        return entries if entries else [self.default_model]

    def check_model_allowed(self, user_id, is_admin, model_ref) -> bool:
        if is_admin:
            return True
        ref = (model_ref or "").strip()
        if ref in ("default", "ha-safe", "plan"):
            return True
        entries = self._entries(user_id or "")
        allowed = entries if entries else [self.default_model]
        return ref in allowed

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def restart(self) -> None:
        return None

    async def new_session(self, mode_id=None, *, user_id=None, is_admin=True, **kwargs) -> dict:
        self.new_sessions.append({"mode_id": mode_id, "user_id": user_id, "kwargs": kwargs})
        return self.snapshot(session_id="sess-new", user_id=user_id, is_admin=is_admin)

    async def set_mode(self, mode_id: str, **kwargs) -> None:
        self.modes_set.append(mode_id)

    async def set_config_option(self, config_id: str, value: str, **kwargs) -> None:
        self.configs_set.append((config_id, value))

    def snapshot(self, *, session_id=None, user_id=None, is_admin=True) -> dict:
        return {
            "connected": True,
            "agentInfo": self.agent_info,
            "workingDir": self.cwd,
            "sessionId": session_id or self.active_session_id,
            "configOptions": [
                {
                    "id": "model",
                    "currentValue": "stub/text#high",
                    "options": [
                        {"value": "stub/text#high", "name": "Text High"},
                        {"value": "stub/text#low", "name": "Text Low"},
                    ],
                },
                {"id": "thought_level", "currentValue": "high", "options": [{"value": "high", "name": "High"}]},
            ],
            "timeline": [],
            "queuedPrompts": [],
            "pendingPermissions": [],
            "btwItems": [],
        }


class FakePoster:
    async def __call__(self, _path, _payload):
        return 200, {"result": "ok"}


class FakeOCApi:
    """Serves the few OpenCode REST endpoints SettingsManager snapshot calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, method: str, path: str, body):
        self.calls.append((method, path))
        if path == "/api/info":
            return 200, {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}}
        if path == "/api/model":
            return 200, {
                "data": [
                    {
                        "id": "text",
                        "modelID": "text",
                        "providerID": "stub",
                        "variants": [{"id": "high"}, {"id": "low"}],
                    }
                ]
            }
        if path in ("/api/mcp", "/api/plugin", "/api/skill", "/api/command", "/api/session?limit=500", "/api/session/active"):
            return 200, {"data": []}
        if path.startswith("/api/experimental/"):
            return 200, {"data": {}}
        return 200, {}

    async def put(self, *_args):
        return 200, None


class ModelRestrictionsUnitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.restrictions_path = self.root / "model_restrictions.json"
        self.options_path = self.root / "options.json"
        self.options_path.write_text("{}", encoding="utf-8")

    def _mgr(self, **kwargs) -> SettingsManager:
        kwargs.setdefault(
            "options_path",
            self.options_path,
        )
        kwargs.setdefault("config_path", self.root / "opencode.json")
        kwargs.setdefault("model_restrictions_path", self.restrictions_path)
        kwargs.setdefault("supervisor_token", "tok")
        kwargs.setdefault("http_post", FakePoster())
        kwargs.setdefault("oc_api", FakeOCApi())

        async def fake_get(path: str):
            if path == "/addons":
                return 200, {"data": {"addons": []}}
            if path == "/core/api/services":
                return 200, []
            return 404, {"message": "not found"}

        kwargs.setdefault("http_get", fake_get)
        kwargs.setdefault(
            "app_mgr",
            AppIntegrationManager(
                config_dir=kwargs["config_path"].parent,
                config_path=kwargs["config_path"],
                supervisor_token="tok",
                http_get=fake_get,
            ),
        )
        return SettingsManager(**kwargs)

    def test_load_fresh_and_malformed_file_is_safe(self) -> None:
        save_model_restrictions(
            {"u-alice": {"name": "alice", "entries": ["stub/text#high"]}},
            self.restrictions_path,
        )
        self.assertEqual(stat.S_IMODE(self.restrictions_path.stat().st_mode), 0o600)
        self.assertEqual(
            load_model_restrictions(self.restrictions_path),
            {"u-alice": {"name": "alice", "entries": ["stub/text#high"]}},
        )
        # A fresh read sees live edits without any cached module state.
        save_model_restrictions(
            {"u-alice": {"name": "alice", "entries": ["stub/text#low"]}},
            self.restrictions_path,
        )
        self.assertEqual(
            load_model_restrictions(self.restrictions_path)["u-alice"]["entries"],
            ["stub/text#low"],
        )
        self.restrictions_path.write_text("{not json", encoding="utf-8")
        self.assertEqual(load_model_restrictions(self.restrictions_path), {})
        self.restrictions_path.write_text("[]", encoding="utf-8")
        self.assertEqual(load_model_restrictions(self.restrictions_path), {})

    def test_update_model_restrictions_validates_and_preserves_names(self) -> None:
        save_model_restrictions(
            {"u-alice": {"name": "alice", "entries": ["stub/old"]}},
            self.restrictions_path,
        )
        mgr = self._mgr()
        view = mgr.update_model_restrictions({"u-alice": ["stub/text#high", "stub/text#high", " "]})
        self.assertEqual(view["u-alice"], {"name": "alice", "entries": ["stub/text#high"]})
        with self.assertRaises(SettingsError):
            mgr.update_model_restrictions({"u-alice": ["not a model"]})
        with self.assertRaises(SettingsError):
            mgr.update_model_restrictions({"": ["stub/text#high"]})
        # Unassigned style: an explicit user record with no entries is accepted.
        view = mgr.update_model_restrictions({"u-bob": []})
        self.assertEqual(view["u-bob"], {"name": "", "entries": []})

    def test_invalid_and_missing_model_entries_are_skipped_and_flagged(self) -> None:
        save_model_restrictions(
            {
                "u-alice": {
                    "name": "alice",
                    "entries": ["stub/text#high", "stub/text#turbo", "stub/gone", "provider/model#low"],
                }
            },
            self.restrictions_path,
        )
        mgr = self._mgr()
        catalog = {"stub/text": {"high", "low"}}
        view = mgr.model_restrictions(catalog)
        self.assertEqual(view["u-alice"]["entries"], ["stub/text#high"])
        self.assertEqual(
            view["u-alice"]["invalid"],
            ["stub/text#turbo", "stub/gone", "provider/model#low"],
        )

    async def test_snapshot_includes_opencode_and_model_restrictions(self) -> None:
        save_model_restrictions(
            {"u-alice": {"name": "alice", "entries": ["stub/text#high", "stub/text#bogus"]}},
            self.restrictions_path,
        )
        snap = await self._mgr().snapshot()
        self.assertEqual(snap["version"], "2.6.4")
        self.assertIn("opencode", snap)
        self.assertEqual(snap["errors"], {})
        self.assertEqual(snap["model_restrictions"]["u-alice"]["entries"], ["stub/text#high"])
        self.assertEqual(snap["model_restrictions"]["u-alice"]["invalid"], ["stub/text#bogus"])


class ModelRestrictionsDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.restrictions_path = self.root / "model_restrictions.json"
        self.options_path = self.root / "options.json"
        self.options_path.write_text("{}", encoding="utf-8")
        save_model_restrictions(
            {"u-alice": {"name": "alice", "entries": ["stub/text#high"]}},
            self.restrictions_path,
        )

    def _getter(self):
        def getter(user_id):
            record = load_model_restrictions(self.restrictions_path).get(user_id) or {}
            return list(record.get("entries") or [])

        return getter

    async def _dispatch(self, client, sent, payload, *, user_id, is_admin, cur_sid=None, settings_mgr=None):
        login = ProviderLogin()

        async def send(p: dict) -> None:
            sent.append(p)

        async def broadcast(_p: dict) -> None:
            return None

        await server._dispatch_ws_command(
            client,
            login,
            broadcast,
            send,
            payload,
            settings_mgr,
            user_id=user_id,
            is_admin=is_admin,
            per_user_state={"active": True},
            get_user_sid=lambda: cur_sid,
            set_user_sid=lambda _sid: None,
        )

    async def test_restricted_user_cannot_switch_outside_allowlist(self) -> None:
        client = FakeRestrictionClient()
        def getter(user_id):
            record = load_model_restrictions(self.restrictions_path).get(user_id) or {}
            return list(record.get("entries") or [])

        client.set_model_restrictions(getter)

        # Model switch outside the list -> rejected, never reaches adapter
        sent: list[dict] = []
        await self._dispatch(client, sent, {"type": "set_config", "configId": "model", "value": "stub/text#low"}, user_id="u-alice", is_admin=False, cur_sid="sess-1")
        self.assertEqual(sent[-1]["type"], "error")
        self.assertIn("not allowed", sent[-1]["error"].lower())
        self.assertEqual(client.configs_set, [])

        # Model switch on the list -> allowed
        sent.clear()
        await self._dispatch(client, sent, {"type": "set_config", "configId": "model", "value": "stub/text#high"}, user_id="u-alice", is_admin=False, cur_sid="sess-1")
        self.assertEqual(client.configs_set, [("model", "stub/text#high")])

        # Effort switch: current model stub/text + effort low -> stub/text#low not listed
        sent.clear()
        await self._dispatch(client, sent, {"type": "set_config", "configId": "thought_level", "value": "low"}, user_id="u-alice", is_admin=False, cur_sid="sess-1")
        self.assertEqual(sent[-1]["type"], "error")
        self.assertIn("not allowed", sent[-1]["error"].lower())

        # Effort switch: stub/text#high is listed -> allowed
        sent.clear()
        await self._dispatch(client, sent, {"type": "set_config", "configId": "thought_level", "value": "high"}, user_id="u-alice", is_admin=False, cur_sid="sess-1")
        self.assertEqual(client.configs_set[-1], ("thought_level", "high"))

        # Agent switch outside list -> rejected; built-in default allowed
        sent.clear()
        await self._dispatch(client, sent, {"type": "set_mode", "modeId": "ha-full-auto"}, user_id="u-alice", is_admin=False, cur_sid="sess-1")
        self.assertEqual(sent[-1]["type"], "error")
        self.assertIn("not allowed", sent[-1]["error"].lower())
        self.assertEqual(client.modes_set, [])
        await self._dispatch(client, sent, {"type": "set_mode", "modeId": "default"}, user_id="u-alice", is_admin=False, cur_sid="sess-1")
        self.assertEqual(client.modes_set, ["default"])

        # New session with a disallowed model -> rejected
        sent.clear()
        await self._dispatch(client, sent, {"type": "new_session", "model": "stub/other"}, user_id="u-alice", is_admin=False, cur_sid="sess-1")
        self.assertEqual(sent[-1]["type"], "error")
        self.assertIn("not allowed", sent[-1]["error"].lower())
        self.assertEqual(client.new_sessions, [])

    async def test_unassigned_user_gets_default_model_only(self) -> None:
        client = FakeRestrictionClient()
        client.set_model_restrictions(self._getter())
        self.assertEqual(client.allowed_models("u-bob", False), ["stub/default"])
        self.assertTrue(client.check_model_allowed("u-bob", False, "stub/default"))
        self.assertFalse(client.check_model_allowed("u-bob", False, "stub/text#high"))

        sent: list[dict] = []
        await self._dispatch(client, sent, {"type": "set_config", "configId": "model", "value": "stub/text#high"}, user_id="u-bob", is_admin=False, cur_sid="sess-1")
        self.assertEqual(sent[-1]["type"], "error")
        await self._dispatch(client, sent, {"type": "set_config", "configId": "model", "value": "stub/default"}, user_id="u-bob", is_admin=False, cur_sid="sess-1")
        self.assertEqual(client.configs_set, [("model", "stub/default")])

    async def test_admin_is_never_restricted(self) -> None:
        client = FakeRestrictionClient()
        client.set_model_restrictions(self._getter())
        sent: list[dict] = []
        await self._dispatch(client, sent, {"type": "set_config", "configId": "model", "value": "anything/at-all"}, user_id="u-admin", is_admin=True, cur_sid="sess-1")
        await self._dispatch(client, sent, {"type": "set_mode", "modeId": "ha-full-auto"}, user_id="u-admin", is_admin=True, cur_sid="sess-1")
        await self._dispatch(client, sent, {"type": "new_session", "model": "anything/at-all"}, user_id="u-admin", is_admin=True, cur_sid="sess-1")
        self.assertEqual(client.configs_set, [("model", "anything/at-all")])
        self.assertEqual(client.modes_set, ["ha-full-auto"])
        self.assertEqual(len(client.new_sessions), 1)
        self.assertEqual(client.allowed_models("u-admin", True), None)

    async def test_restriction_changes_apply_live_without_cached_state(self) -> None:
        client = FakeRestrictionClient()
        client.set_model_restrictions(self._getter())
        self.assertTrue(client.check_model_allowed("u-alice", False, "stub/text#high"))
        self.assertFalse(client.check_model_allowed("u-alice", False, "stub/text#low"))
        save_model_restrictions(
            {"u-alice": {"name": "alice", "entries": ["stub/text#low"]}},
            self.restrictions_path,
        )
        self.assertFalse(client.check_model_allowed("u-alice", False, "stub/text#high"))
        self.assertTrue(client.check_model_allowed("u-alice", False, "stub/text#low"))

    async def test_wired_getter_matches_adapter_user_id_contract(self) -> None:
        # The server wires getter(user_id) -> list of entries (OCClient's contract).
        client = FakeRestrictionClient()
        mgr = SettingsManager(
            options_path=self.options_path,
            config_path=self.root / "opencode.json",
            model_restrictions_path=self.restrictions_path,
            supervisor_token="tok",
            http_post=FakePoster(),
            oc_api=FakeOCApi(),
        )
        app = server.create_app(
            acp=client,
            ttyd_url="",
            settings=mgr,
            model_restrictions_path=self.restrictions_path,
        )
        try:
            self.assertIsNotNone(client.getter)
            self.assertEqual(client.getter("u-alice"), ["stub/text#high"])
            self.assertEqual(client.getter("u-nobody"), [])
            self.assertEqual(client.getter(None), [])
        finally:
            await app.cleanup()


class ModelRestrictionsWebSocketTests(unittest.IsolatedAsyncioTestCase):
    async def _make_env(self) -> tuple[TestClient, FakeRestrictionClient, SettingsManager, Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        restrictions_path = root / "model_restrictions.json"
        save_model_restrictions(
            {"u-alice": {"name": "alice", "entries": ["stub/text#high"]}},
            restrictions_path,
        )
        options_path = root / "options.json"
        options_path.write_text(json.dumps({"allowed_non_admin_users": ["alice"]}), encoding="utf-8")

        client = FakeRestrictionClient()
        mgr = SettingsManager(
            options_path=options_path,
            config_path=root / "opencode.json",
            model_restrictions_path=restrictions_path,
            supervisor_token="tok-sup",
            http_post=FakePoster(),
            oc_api=FakeOCApi(),
        )
        app = server.create_app(
            acp=client,
            ttyd_url="",
            settings=mgr,
            model_restrictions_path=restrictions_path,
        )

        users = [
            {"id": "u-admin", "username": "admin", "is_owner": True, "is_active": True, "group_ids": ["system-admin"]},
            {"id": "u-alice", "username": "alice", "is_owner": False, "is_active": True, "group_ids": ["system-users"]},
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
        return http, client, mgr, restrictions_path

    async def test_snapshot_allowlist_and_settings_visibility(self) -> None:
        http, client, _mgr, restrictions_path = await self._make_env()

        # Non-admin sees their allowlist (modelAllowlist + allowedModels) in state_sync
        ws_alice = await http.ws_connect("/ws", headers={"X-Remote-User-Id": "u-alice"})
        alice_sync = await ws_alice.receive_json()
        self.assertEqual(alice_sync["type"], "state_sync")
        state = alice_sync["state"]
        self.assertIs(state["isAdmin"], False)
        self.assertEqual(state["modelAllowlist"], ["stub/text#high"])
        self.assertEqual(state["allowedModels"], ["stub/text#high"])
        self.assertIsInstance(state["providers"], list)

        # Admin is unrestricted (null allowlist)
        ws_admin = await http.ws_connect("/ws", headers={"X-Remote-User-Id": "u-admin"})
        admin_sync = await ws_admin.receive_json()
        self.assertEqual(admin_sync["type"], "state_sync")
        self.assertIs(admin_sync["state"]["isAdmin"], True)
        self.assertIsNone(admin_sync["state"]["modelAllowlist"])

        # Non-admin settings_get does not expose model_restrictions
        await ws_alice.send_json({"type": "settings_get"})
        alice_settings = await ws_alice.receive_json()
        self.assertEqual(alice_settings["type"], "settings_state")
        self.assertNotIn("model_restrictions", alice_settings["settings"])

        # Admin settings_get exposes model_restrictions, and edits apply live
        await ws_admin.send_json({"type": "settings_get"})
        admin_settings = await ws_admin.receive_json()
        self.assertEqual(admin_settings["type"], "settings_state")
        self.assertIn("model_restrictions", admin_settings["settings"])
        self.assertEqual(
            admin_settings["settings"]["model_restrictions"]["u-alice"]["entries"],
            ["stub/text#high"],
        )

        await ws_admin.send_json(
            {
                "type": "settings_update",
                "scope": "model_restrictions",
                "patch": {"u-alice": ["stub/text#low"], "u-bob": []},
            }
        )
        result = await ws_admin.receive_json()
        self.assertEqual(result["type"], "settings_result")
        self.assertTrue(result["ok"], result)
        await ws_admin.receive_json()  # settings_state
        saved = load_model_restrictions(restrictions_path)
        self.assertEqual(saved["u-alice"]["entries"], ["stub/text#low"])
        self.assertEqual(saved["u-bob"]["entries"], [])

        # The running user's next sync reflects the live change through the wired getter
        await ws_alice.send_json({"type": "sync"})
        alice_resync = await ws_alice.receive_json()
        self.assertEqual(alice_resync["state"]["modelAllowlist"], ["stub/text#low"])

        # Non-admin attempting to edit restrictions is rejected as admin-only
        await ws_alice.send_json(
            {"type": "settings_update", "scope": "model_restrictions", "patch": {"u-alice": ["stub/text#high"]}}
        )
        denied = await ws_alice.receive_json()
        self.assertEqual(denied["type"], "error")
        self.assertIn("administrator", denied["error"].lower())

        # Non-admin switch outside the (now live-updated) allowlist is rejected
        await ws_alice.send_json({"type": "set_config", "configId": "model", "value": "stub/text#high"})
        denied_cfg = await ws_alice.receive_json()
        self.assertEqual(denied_cfg["type"], "error")
        self.assertIn("not allowed", denied_cfg["error"].lower())

        await ws_alice.close()
        await ws_admin.close()


if __name__ == "__main__":
    unittest.main()
