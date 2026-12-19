"""Tests for SettingsManager (OpenCode config, add-on options, REST actions)."""

from __future__ import annotations

import json
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(str(_FALLBACK))

import oc_config  # noqa: E402
from app_integrations import AppIntegrationManager  # noqa: E402
from settings_manager import (  # noqa: E402
    SettingsError,
    SettingsManager,
    _mask_url,
    load_model_restrictions,
    save_model_restrictions,
)
import server  # noqa: E402


class FakeOCApi:
    """Records REST calls against a canned OpenCode API."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.fail_paths: dict[str, tuple[int, dict]] = {}
        now_ms = int(time.time() * 1000)
        self.info = {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}}
        self.mcp = [
            {"name": "home-assistant", "status": {"status": "connected"}, "title": "Home Assistant"},
            {"name": "secret", "status": {"status": "failed", "error": "boom"}},
            {"name": "github", "status": {"status": "disabled"}},
        ]
        self.plugins = [
            {
                "id": "ha-harness",
                "source": {"type": "local", "path": "/data/.config/opencode/plugins/ha-harness/index.ts"},
                "state": {"status": "active"},
                "features": {},
            },
            {
                "source": {"type": "package", "target": "opencode-foo", "version": "1.2.0"},
                "state": {"status": "failed", "error": "load failed"},
                "features": {},
            },
        ]
        self.skills = [
            {"id": "ha-automations", "name": "ha-automations", "description": "Build automations", "path": "/x", "content": ""}
        ]
        self.commands = [{"name": "review", "description": "Review code"}, {"name": "workflow"}]
        self.sessions = [
            {"id": "sess-old", "time": {"created": now_ms - 60 * 86400 * 1000, "updated": now_ms - 60 * 86400 * 1000}},
            {"id": "sess-new", "time": {"created": now_ms, "updated": now_ms}},
            {"id": "sess-active", "time": {"created": now_ms, "updated": now_ms}},
        ]
        self.active = {"sess-active": {"type": "running"}}
        self.models = [
            {"id": "text", "modelID": "text", "providerID": "stub", "variants": [{"id": "high"}]}
        ]
        self.usage = {"groups": [{"buckets": [{"remaining_fraction": 0.5}]}]}
        self.stats = {"totalSessions": 3}

    async def __call__(self, method: str, path: str, body):
        self.calls.append((method, path, body))
        base = path.split("?", 1)[0]
        if base in self.fail_paths:
            return self.fail_paths[base]
        if method == "GET":
            if path == "/api/info":
                return 200, self.info
            if path == "/api/mcp":
                return 200, {"location": {}, "data": self.mcp}
            if path == "/api/plugin":
                return 200, {"location": {}, "data": self.plugins}
            if path == "/api/skill":
                return 200, {"location": {}, "data": self.skills}
            if path == "/api/command":
                return 200, {"location": {}, "data": self.commands}
            if path.startswith("/api/session?"):
                return 200, {"data": self.sessions, "cursor": {}}
            if path == "/api/session/active":
                return 200, {"data": self.active}
            if path == "/api/model":
                return 200, {"location": {}, "data": self.models}
            if path.startswith("/api/experimental/usage/limits"):
                return 200, {"location": {}, "data": self.usage}
            if path.startswith("/api/experimental/session/stats"):
                return 200, {"data": self.stats}
            return 404, {"message": "not found"}
        if method in ("POST", "PUT", "DELETE", "PATCH"):
            if path == "/api/location/reload":
                return 204, None
            if path.startswith("/api/plugin/"):
                return 200, {"data": {}}
            if path.startswith("/api/session/") and path.endswith("/compact"):
                return 200, {"data": {}}
            if "/api/experimental/mcp/" in path:
                return 204, None
            return 200, {"data": {}}
        return 404, {"message": "not found"}


class FakePoster:
    def __init__(self, status: int = 200, body: dict | None = None) -> None:
        self.status = status
        self.body = body or {"result": "ok"}
        self.calls: list[tuple[str, dict | None]] = []

    async def __call__(self, path: str, payload: dict | None):
        self.calls.append((path, payload))
        return self.status, self.body


class SettingsManagerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.config_dir = self.root / "opencode-config"
        self.config_path = self.config_dir / "opencode.json"
        self.options = self.root / "options.json"
        self.restrictions = self.root / "model_restrictions.json"
        self.poster = FakePoster()
        self.oc_api = FakeOCApi()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make(self, token: str = "tok", **kwargs) -> SettingsManager:
        async def fake_get(path: str):
            if path == "/core/api/services":
                return (
                    200,
                    [
                        {
                            "domain": "notify",
                            "services": {
                                "mobile_app_pixel_8": {
                                    "name": "Send a notification to Pixel 8",
                                    "description": "Send a notification to Pixel 8",
                                },
                                "notify": {"name": "Notify"},
                                "persistent_notification": {"name": "Persistent Notification"},
                            },
                        }
                    ],
                )
            if path == "/addons":
                return 200, {"data": {"addons": []}}
            return 404, {"message": "Not found"}

        app_mgr = AppIntegrationManager(
            config_dir=self.config_dir,
            config_path=self.config_path,
            supervisor_token=token,
            http_get=fake_get,
        )
        kwargs.setdefault("options_path", self.options)
        kwargs.setdefault("config_path", self.config_path)
        kwargs.setdefault("model_restrictions_path", self.restrictions)
        kwargs.setdefault("supervisor_token", token)
        kwargs.setdefault("http_post", self.poster)
        kwargs.setdefault("http_get", fake_get)
        kwargs.setdefault("oc_api", self.oc_api)
        kwargs.setdefault("app_mgr", app_mgr)
        return SettingsManager(**kwargs)

    # -- opencode config ---------------------------------------------------

    def test_update_opencode_settings_preserves_unknown_and_addon_keys(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(
                {
                    "somethingNew": {"a": 1},
                    "theme": "dark",
                    "default_agent": "ha-safe",
                    "permissions": [{"action": "shell", "resource": "*", "effect": "ask"}],
                    "compaction": {"auto": True, "keep": {"tokens": 1000}},
                }
            )
        )
        mgr = self.make()
        view = mgr.opencode_settings()
        self.assertEqual(view["share"], "manual")
        self.assertTrue(view["snapshots"])
        self.assertEqual(view["compaction"], {"auto": True, "keep": {"tokens": 1000}})

        updated = mgr.update_opencode_settings(
            {
                "model": "stub/text#high",
                "share": "disabled",
                "snapshots": False,
                "compaction": {"background": False, "buffer": "80%"},
                "tool_output": {"max_lines": 500},
            }
        )
        saved = json.loads(self.config_path.read_text())
        self.assertEqual(saved["somethingNew"], {"a": 1})
        self.assertEqual(saved["theme"], "dark")
        self.assertEqual(saved["default_agent"], "ha-safe")
        self.assertEqual(saved["permissions"], [{"action": "shell", "resource": "*", "effect": "ask"}])
        # OpenCode only reads the effort variant from the object form.
        self.assertEqual(saved["model"], {"providerID": "stub", "model": "text", "variant": "high"})
        self.assertEqual(saved["share"], "disabled")
        self.assertFalse(saved["snapshots"])
        self.assertEqual(saved["compaction"], {"auto": True, "keep": {"tokens": 1000}, "background": False, "buffer": "80%"})
        self.assertEqual(saved["tool_output"], {"max_lines": 500})
        self.assertEqual(updated["model"], "stub/text#high")
        self.assertEqual(stat.S_IMODE(self.config_path.stat().st_mode), 0o600)

        # Clearing model removes the key
        mgr.update_opencode_settings({"model": ""})
        self.assertNotIn("model", json.loads(self.config_path.read_text()))
        mgr.update_opencode_settings({"model": "stub/text"})
        self.assertEqual(json.loads(self.config_path.read_text())["model"], "stub/text")

        # Permission presets/toggles save user rules while baseline guardrails stay first.
        mgr.update_opencode_settings({"permissions": [{"action": "shell", "resource": "ha core check *", "effect": "deny"}]})
        perms = json.loads(self.config_path.read_text())["permissions"]
        self.assertEqual(perms[-1], {"action": "shell", "resource": "ha core check *", "effect": "deny"})
        self.assertEqual(perms[:-1], oc_config.BASELINE_PERMISSIONS)
        mgr.update_opencode_settings({"permissions": []})
        self.assertEqual(json.loads(self.config_path.read_text())["permissions"], oc_config.BASELINE_PERMISSIONS)

    def test_update_opencode_settings_rejects_bad_input(self) -> None:
        mgr = self.make()
        for patch in (
            {"default_agent": "plan"},  # add-on owned
            {"notASetting": 1},
            {"model": "not a model"},
            {"share": "public"},
            {"snapshots": "yes"},
            {"compaction": {"auto": "yes"}},
            {"compaction": {"unknown": True}},
            {"tool_output": {"max_lines": 0}},
            {"tool_output": {"max_lines": True}},
            {"tool_output": {"bogus": 1}},
        ):
            with self.subTest(patch=patch):
                with self.assertRaises(SettingsError):
                    mgr.update_opencode_settings(patch)
        self.assertFalse(self.config_path.exists())

    # -- add-on options ----------------------------------------------------

    async def test_addon_options_merge_and_post_to_supervisor(self) -> None:
        self.options.write_text(
            json.dumps(
                {
                    "ha_mcp": True,
                    "event_token": "secret-token",
                    "execution_mode": "default",
                    "allow_full_auto": False,
                    "backup_retention_days": 14,
                }
            )
        )
        mgr = self.make()
        view = mgr.addon_options()
        self.assertTrue(view["event_token_set"])
        self.assertNotIn("event_token", view)
        self.assertTrue(view["available"])

        await mgr.update_addon_options({"ha_mcp": False, "execution_mode": "plan", "backup_retention_days": 30})
        path, payload = self.poster.calls[-1]
        self.assertEqual(path, "/addons/self/options")
        self.assertEqual(
            payload["options"],
            {
                "ha_mcp": False,
                "event_token": "secret-token",
                "execution_mode": "plan",
                "allow_full_auto": False,
                "backup_retention_days": 30,
            },
        )
        self.assertEqual(stat.S_IMODE(self.options.stat().st_mode), 0o600)

        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"execution_mode": "yolo"})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"execution_mode": "auto"})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"allow_full_auto": True})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"enable_terminal_tab": False})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"allowed_non_admin_users": ["alice"]})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"unknown": True})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"working_directory": "relative"})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"backup_retention_days": 0})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"backup_retention_days": True})

        self.options.write_text(json.dumps({"allow_full_auto": True, "execution_mode": "default"}))
        updated = await mgr.update_addon_options({"execution_mode": "auto"})
        self.assertEqual(updated["execution_mode"], "auto")

    async def test_addon_options_need_supervisor(self) -> None:
        mgr = self.make(token="")
        self.assertFalse(mgr.addon_options()["available"])
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"ha_mcp": False})
        self.poster.status = 400
        with self.assertRaises(SettingsError):
            await self.make().update_addon_options({"ha_mcp": False})

    async def test_settings_state_includes_non_admin_ha_users(self) -> None:
        self.options.write_text(json.dumps({"allowed_non_admin_users": ["bob"]}), encoding="utf-8")
        sent: list[dict] = []

        async def send(payload: dict) -> None:
            sent.append(payload)

        app = {
            "auth_users_cache": {
                "users": {
                    "uid-bob": {"username": "bob", "name": "Bob", "is_active": True, "group_ids": []},
                    "uid-admin": {"username": "admin", "name": "Admin", "is_active": True, "is_owner": True},
                    "uid-other": {"username": "other", "name": "Other", "is_active": True, "group_ids": []},
                },
                "expires_at": time.monotonic() + 100,
            }
        }
        await server._handle_settings_command(self.make(), send, "settings_get", {}, is_admin=True, app=app)
        self.assertEqual(sent[-1]["type"], "settings_state")
        self.assertEqual(
            sent[-1]["settings"]["ha_users"],
            [
                {"userId": "uid-bob", "username": "bob", "name": "Bob", "allowed": True},
                {"userId": "uid-other", "username": "other", "name": "Other", "allowed": False},
            ],
        )
        self.assertNotIn("ha_users", (await self._settings_for_non_admin()))

    async def _settings_for_non_admin(self) -> dict:
        sent: list[dict] = []

        async def send(payload: dict) -> None:
            sent.append(payload)

        await server._handle_settings_command(self.make(), send, "settings_get", {}, is_admin=False)
        return sent[-1]["settings"]

    def test_write_json_atomic_enforces_0600_permissions(self) -> None:
        save_model_restrictions({"u-a": {"name": "a", "entries": ["stub/text#high"]}}, self.restrictions)
        self.assertEqual(stat.S_IMODE(self.restrictions.stat().st_mode), 0o600)

        self.options.write_text(json.dumps({"allow_full_auto": False, "enable_terminal_tab": True}))
        os_chmod = self.options.chmod
        os_chmod(0o644)
        view = self.make().addon_options()
        self.assertFalse(view["allow_full_auto"])
        self.assertTrue(view["enable_terminal_tab"])

    # -- models / restrictions --------------------------------------------

    def test_restrictions_loader_round_trip(self) -> None:
        save_model_restrictions({"u-a": {"name": "Alice", "entries": ["stub/text#high"]}}, self.restrictions)
        loaded = load_model_restrictions(self.restrictions)
        self.assertEqual(loaded, {"u-a": {"name": "Alice", "entries": ["stub/text#high"]}})

    # -- REST snapshot -----------------------------------------------------

    async def test_snapshot_builds_sections_from_rest(self) -> None:
        save_model_restrictions(
            {"u-alice": {"name": "alice", "entries": ["stub/text#high", "stub/missing#low"]}},
            self.restrictions,
        )
        snap = await self.make().snapshot()
        self.assertEqual(snap["version"], "2.6.4")
        self.assertEqual([s["name"] for s in snap["mcp"]], ["home-assistant", "secret", "github"])
        self.assertTrue(snap["mcp"][0]["enabled"])
        self.assertEqual(snap["mcp"][1]["status"], "failed")
        self.assertEqual(snap["mcp"][1]["error"], "boom")
        self.assertFalse(snap["mcp"][2]["enabled"])
        self.assertEqual(
            snap["plugins"],
            [
                {
                    "name": "ha-harness",
                    "version": "",
                    "source": "/data/.config/opencode/plugins/ha-harness/index.ts",
                    "description": "",
                    "enabled": True,
                    "status": "active",
                },
                {
                    "name": "opencode-foo",
                    "version": "1.2.0",
                    "source": "opencode-foo",
                    "description": "load failed",
                    "enabled": False,
                    "status": "failed",
                },
            ],
        )
        self.assertEqual(snap["skills"], [{"name": "ha-automations", "description": "Build automations"}])
        self.assertEqual(
            snap["commands"],
            [{"name": "review", "description": "Review code"}, {"name": "workflow", "description": ""}],
        )
        self.assertEqual(snap["conversations"], {"count": 3, "size": ""})
        self.assertEqual(snap["usage"], {"groups": [{"buckets": [{"remaining_fraction": 0.5}]}]})
        self.assertEqual(snap["stats"], {"totalSessions": 3})
        self.assertEqual(snap["model_restrictions"]["u-alice"]["entries"], ["stub/text#high"])
        self.assertEqual(snap["model_restrictions"]["u-alice"]["invalid"], ["stub/missing#low"])
        self.assertEqual(
            snap["models"],
            [{"id": "stub/text", "name": "text", "provider": "stub", "variants": ["high"]}],
        )
        self.assertIn("opencode", snap)
        self.assertIn("addon", snap)
        self.assertIn("harness", snap)
        self.assertEqual(
            [s["service"] for s in snap["notify_services"]],
            ["notify.mobile_app_pixel_8", "notify.notify", "notify.persistent_notification"],
        )
        self.assertEqual(snap["errors"], {})

    async def test_snapshot_reports_errors_per_section(self) -> None:
        self.oc_api.fail_paths = {"/api/mcp": (500, {"message": "Authorization: Bearer topsecret rejected"})}
        snap = await self.make().snapshot()
        self.assertEqual(snap["mcp"], [])
        self.assertIn("mcp", snap["errors"])
        self.assertNotIn("topsecret", snap["errors"]["mcp"])
        self.assertIn("[REDACTED]", snap["errors"]["mcp"])

    # -- actions -----------------------------------------------------------

    async def test_mcp_actions_use_opencode_rest(self) -> None:
        mgr = self.make()
        await mgr.run_action("mcp_disable", {"name": "github"})
        await mgr.run_action("mcp_enable", {"name": "github"})
        await mgr.run_action("mcp_remove", {"name": "github"})
        await mgr.run_action(
            "mcp_add",
            {"name": "api", "target": "https://example.com/mcp", "headers": ["Authorization: Bearer x"]},
        )
        await mgr.run_action(
            "mcp_add",
            {"name": "gh", "target": "docker run -i ghcr.io/github/mcp", "env": ["GITHUB_TOKEN=abc"]},
        )
        calls = [(m, p, b) for (m, p, b) in self.oc_api.calls if "/api/experimental/mcp/" in p]
        self.assertEqual(
            calls,
            [
                ("POST", "/api/experimental/mcp/github/disconnect", {}),
                ("POST", "/api/experimental/mcp/github/connect", {}),
                ("DELETE", "/api/experimental/mcp/github", None),
                (
                    "PUT",
                    "/api/experimental/mcp/api",
                    {"config": {"type": "remote", "url": "https://example.com/mcp", "headers": {"Authorization": "Bearer x"}}},
                ),
                (
                    "PUT",
                    "/api/experimental/mcp/gh",
                    {
                        "config": {
                            "type": "local",
                            "command": ["docker", "run", "-i", "ghcr.io/github/mcp"],
                            "environment": {"GITHUB_TOKEN": "abc"},
                        }
                    },
                ),
            ],
        )

    async def test_conversation_and_maintenance_actions(self) -> None:
        mgr = self.make()
        msg = await mgr.run_action("conversations_clean", {"olderThan": "30d"})
        self.assertIn("Deleted 1", msg)
        deleted = [p for (m, p, _b) in self.oc_api.calls if m == "DELETE"]
        self.assertEqual(deleted, ["/api/session/sess-old"])

        msg = await mgr.run_action("conversations_compact")
        self.assertIn("2", msg)
        compacted = [p for (m, p, _b) in self.oc_api.calls if m == "POST" and p.endswith("/compact")]
        self.assertEqual(compacted, ["/api/session/sess-old/compact", "/api/session/sess-new/compact"])

        await mgr.run_action("compact", {"sessionId": "sess-new"})
        self.assertEqual(self.oc_api.calls[-1][:2], ("POST", "/api/session/sess-new/compact"))
        await mgr.run_action("restart")
        self.assertEqual(self.oc_api.calls[-1][:2], ("POST", "/api/location/reload"))
        await mgr.run_action("plugin_update", {"targets": ["opencode-foo"]})
        self.assertEqual(self.oc_api.calls[-1], ("POST", "/api/plugin/update", {"targets": ["opencode-foo"]}))
        await mgr.run_action("plugin_check", {"target": "opencode-foo"})
        self.assertEqual(self.oc_api.calls[-1], ("POST", "/api/plugin/check", {"target": "opencode-foo"}))
        msg = await mgr.run_action("cli_update")
        self.assertIn("2.6.4", msg)
        await mgr.run_action("addon_restart")
        self.assertEqual(self.poster.calls[-1][0], "/addons/self/restart")

    async def test_actions_reject_bad_input(self) -> None:
        mgr = self.make()
        for action, args in [
            ("mcp_remove", {"name": "../etc"}),
            ("mcp_remove", {"name": "--all"}),
            ("mcp_enable", {"name": "a b"}),
            ("conversations_clean", {"olderThan": "1s"}),
            ("compact", {"sessionId": "../bad"}),
            ("mcp_add", {"name": "x", "target": "https://a", "headers": ["bad header"]}),
            ("mcp_add", {"name": "x", "target": "https://a", "env": ["BAD"]}),
            ("rm_everything", {}),
        ]:
            with self.subTest(action=action, args=args):
                with self.assertRaises(SettingsError):
                    await mgr.run_action(action, args)

    async def test_mcp_add_gates_stdio_when_terminal_tab_disabled(self) -> None:
        self.options.write_text(json.dumps({"enable_terminal_tab": False}))
        mgr = self.make()
        with self.assertRaises(SettingsError):
            await mgr.run_action("mcp_add", {"name": "gh", "target": "npx -y @github/mcp-server"})
        await mgr.run_action("mcp_add", {"name": "api", "target": "https://example.com/mcp"})
        self.assertEqual(
            [c for c in self.oc_api.calls if "/api/experimental/mcp/api" in c[1]],
            [("PUT", "/api/experimental/mcp/api", {"config": {"type": "remote", "url": "https://example.com/mcp"}})],
        )

    async def test_failed_rest_call_raises_with_redacted_message(self) -> None:
        self.oc_api.fail_paths = {"/api/experimental/mcp/x": (400, {"message": "Authorization: Bearer abc123 rejected"})}
        with self.assertRaises(SettingsError) as ctx:
            await self.make().run_action("mcp_remove", {"name": "x"})
        self.assertNotIn("abc123", str(ctx.exception))

    async def test_notify_test_action(self) -> None:
        self.options.write_text(json.dumps({"notify_services": ["notify.mobile_app_a", "notify.mobile_app_b"]}))
        mgr = self.make()
        from notifier import HANotifier

        poster = FakePoster()
        mgr.notifier = HANotifier(options_path=self.options, supervisor_token="tok", http_post=poster)
        message = await mgr.run_action("notify_test")
        self.assertEqual(message, "Test notification sent to 2 devices.")
        self.assertEqual(poster.calls[-1][0], "/core/api/services/notify/mobile_app_b")

    # -- harness -----------------------------------------------------------

    def test_harness_reports_plugin_installation(self) -> None:
        h = self.make().harness()
        self.assertFalse(h["installed"])
        (self.config_dir / "plugins" / "ha-harness").mkdir(parents=True)
        h = self.make().harness()
        self.assertTrue(h["installed"])

    def test_mask_url(self) -> None:
        self.assertEqual(_mask_url("http://supervisor/core/api/mcp"), "http://supervisor/core/api/mcp")
        self.assertEqual(_mask_url("http://10.0.0.1:9583/private_-c4FrEDdzU-93O8NorpOWA?x=1"), "http://10.0.0.1:9583/…")


class SettingsWebSocketCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_commands_reply_with_result_and_state(self) -> None:
        import server

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        options = root / "o.json"
        options.write_text("{}", encoding="utf-8")
        api = FakeOCApi()

        async def fake_get(path: str):
            if path == "/addons":
                return 200, {"data": {"addons": []}}
            return 200, []

        mgr = SettingsManager(
            options_path=options,
            config_path=root / "opencode.json",
            model_restrictions_path=root / "model_restrictions.json",
            supervisor_token="",
            http_post=FakePoster(),
            http_get=fake_get,
            oc_api=api,
            app_mgr=AppIntegrationManager(
                config_dir=root,
                config_path=root / "opencode.json",
                supervisor_token="",
                http_get=fake_get,
            ),
        )
        sent: list[dict] = []

        async def send_json(payload: dict) -> None:
            sent.append(payload)

        async def broadcast(_payload: dict) -> None:
            return None

        await server._dispatch_ws_command(
            None,
            None,
            broadcast,
            send_json,
            {"type": "settings_update", "scope": "opencode", "patch": {"snapshots": False}},
            mgr,
        )
        self.assertEqual([m["type"] for m in sent], ["settings_result", "settings_state"])
        self.assertTrue(sent[0]["ok"])
        self.assertFalse(sent[1]["settings"]["opencode"]["snapshots"])

        sent.clear()
        await server._dispatch_ws_command(
            None, None, broadcast, send_json,
            {"type": "settings_update", "scope": "addon", "patch": {"ha_mcp": False}},
            mgr,
        )
        self.assertFalse(sent[0]["ok"])
        self.assertIn("Home Assistant", sent[0]["message"])

        sent.clear()
        await server._dispatch_ws_command(
            None, None, broadcast, send_json,
            {"type": "settings_update", "scope": "model_restrictions", "patch": {"u-alice": ["stub/text#high"]}},
            mgr,
        )
        self.assertTrue(sent[0]["ok"], sent[0])
        self.assertEqual(sent[1]["settings"]["model_restrictions"]["u-alice"]["entries"], ["stub/text#high"])

        sent.clear()
        await server._dispatch_ws_command(None, None, broadcast, send_json, {"type": "settings_get"}, mgr)
        self.assertEqual([m["type"] for m in sent], ["settings_state"])

        sent.clear()
        await server._dispatch_ws_command(
            None, None, broadcast, send_json,
            {"type": "settings_update", "scope": "agy", "patch": {"model": "x"}},
            mgr,
        )
        self.assertFalse(sent[0]["ok"])
        self.assertIn("Unknown settings scope", sent[0]["message"])


if __name__ == "__main__":
    unittest.main()
