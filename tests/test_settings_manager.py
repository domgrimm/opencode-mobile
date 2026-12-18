"""Tests for SettingsManager and the Settings WebSocket commands."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "antigravity-mobile" / "app"
sys.path.insert(0, str(APP_DIR))

from app_integrations import AppIntegrationManager  # noqa: E402
from settings_manager import SettingsError, SettingsManager, _mask_url  # noqa: E402

MCP_TABLE = (
    "NAME            TYPE   STATUS    COMMAND/URL\n"
    "home-assistant  http   enabled   http://supervisor/core/api/mcp\n"
    "secret          http   disabled  https://example.com/private_abcdefghijklmnopqrstuv?key=1\n"
    "github          stdio  enabled   npx -y @github/mcp-server\n"
)


class FakeRunner:
    """Records agy argument lists and replies from a table of canned outputs."""

    def __init__(self, replies: dict[tuple[str, ...], tuple[int, str, str]] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.replies = replies or {}

    async def __call__(self, args: list[str], timeout: float) -> tuple[int, str, str]:
        self.calls.append(args)
        key = tuple(args[1:])
        for prefix, reply in self.replies.items():
            if key[: len(prefix)] == prefix:
                return reply
        return (0, "", "")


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
        self.home = Path(self.tmp.name) / "home"
        self.cli_dir = self.home / ".gemini" / "antigravity-cli"
        self.cli_dir.mkdir(parents=True)
        self.options = Path(self.tmp.name) / "options.json"
        self.runner = FakeRunner()
        self.poster = FakePoster()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make(self, token: str = "tok") -> SettingsManager:
        async def fake_get(path: str) -> tuple[int, dict | list]:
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
            return (200, {"data": {"addons": []}})

        app_mgr = AppIntegrationManager(
            config_dir=self.home / ".gemini" / "config",
            supervisor_token=token,
            http_get=fake_get,
        )
        return SettingsManager(
            home=self.home,
            options_path=self.options,
            agy_command=["agy"],
            supervisor_token=token,
            runner=self.runner,
            http_post=self.poster,
            http_get=fake_get,
            app_mgr=app_mgr,
        )

    # -- settings.json -----------------------------------------------------

    def test_update_agy_settings_preserves_unknown_keys(self) -> None:
        path = self.cli_dir / "settings.json"
        path.write_text(json.dumps({"enableTerminalSandbox": False, "somethingNew": {"a": 1}, "permissions": {"allow": ["read_file(*)"], "deny": ["x(y)"]}}))
        mgr = self.make()
        view = mgr.update_agy_settings(
            {
                "allowNonWorkspaceAccess": True,
                "runningLightSpeed": "fast",
                "additionalDirectories": ["/share", "/share", "  "],
                "permissionsAllow": ["read_file(*)", "command(ha core check)"],
                "model": "Gemini 4 Neon (High)",
            }
        )
        saved = json.loads(path.read_text())
        self.assertEqual(saved["somethingNew"], {"a": 1})
        self.assertEqual(saved["permissions"]["deny"], ["x(y)"])
        self.assertEqual(saved["permissions"]["allow"], ["read_file(*)", "command(ha core check)"])
        self.assertEqual(saved["additionalDirectories"], ["/share"])
        self.assertIs(saved["enableTerminalSandbox"], False)
        self.assertEqual(view["runningLightSpeed"], "fast")
        self.assertEqual(view["model"], "Gemini 4 Neon (High)")

        mgr.update_agy_settings({"runningLightSpeed": ""})
        self.assertNotIn("runningLightSpeed", json.loads(path.read_text()))

    def test_update_agy_settings_rejects_bad_input(self) -> None:
        mgr = self.make()
        with self.assertRaises(SettingsError):
            mgr.update_agy_settings({"permissionsAllow": ["rm -rf /"]})
        with self.assertRaises(SettingsError):
            mgr.update_agy_settings({"trustedWorkspaces": ["relative/path"]})
        with self.assertRaises(SettingsError):
            mgr.update_agy_settings({"enableTerminalSandbox": True})
        with self.assertRaises(SettingsError):
            mgr.update_agy_settings({"notASetting": 1})
        with self.assertRaises(SettingsError):
            mgr.update_agy_settings({"allowNonWorkspaceAccess": "yes"})
        self.assertFalse((self.cli_dir / "settings.json").exists())

    # -- add-on options ----------------------------------------------------

    async def test_addon_options_merge_and_post_to_supervisor(self) -> None:
        self.options.write_text(json.dumps({"enable_ha_mcp": True, "gemini_api_key": "secret", "execution_mode": "default"}))
        mgr = self.make()
        view = mgr.addon_options()
        self.assertTrue(view["gemini_api_key_set"])
        self.assertNotIn("gemini_api_key", view)
        self.assertTrue(view["available"])

        await mgr.update_addon_options({"enable_ha_mcp": False, "execution_mode": "plan"})
        path, payload = self.poster.calls[-1]
        self.assertEqual(path, "/addons/self/options")
        self.assertEqual(payload["options"], {"enable_ha_mcp": False, "gemini_api_key": "secret", "execution_mode": "plan"})
        self.assertEqual(stat.S_IMODE(self.options.stat().st_mode), 0o600)

        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"execution_mode": "yolo"})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"execution_mode": "turbo"})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"allow_turbo_mode": True})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"enable_terminal_tab": False})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"allowed_non_admin_users": ["alice"]})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"unknown": True})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"working_directory": "relative"})

        self.options.write_text(json.dumps({"allow_turbo_mode": True, "execution_mode": "default"}))
        updated = await mgr.update_addon_options({"execution_mode": "turbo"})
        self.assertEqual(updated["execution_mode"], "turbo")

    def test_write_json_atomic_enforces_0600_permissions(self) -> None:
        path = self.cli_dir / "settings.json"
        path.write_text("{}")
        os.chmod(path, 0o644)
        self.make().update_agy_settings({"allowNonWorkspaceAccess": True})
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

        self.options.write_text(json.dumps({"allow_turbo_mode": False, "enable_terminal_tab": True}))
        os.chmod(self.options, 0o644)
        view = self.make().addon_options()
        self.assertFalse(view["allow_turbo_mode"])
        self.assertTrue(view["enable_terminal_tab"])

    async def test_addon_options_need_supervisor(self) -> None:
        mgr = self.make(token="")
        self.assertFalse(mgr.addon_options()["available"])
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"enable_ha_mcp": False})
        self.poster.status = 400
        with self.assertRaises(SettingsError):
            await self.make().update_addon_options({"enable_ha_mcp": False})

    # -- CLI ---------------------------------------------------------------

    async def test_snapshot_parses_cli_output(self) -> None:
        self.runner.replies = {
            ("--version",): (0, "1.5.30\n", ""),
            ("mcp", "list"): (0, MCP_TABLE, ""),
            ("plugin", "list", "--json"): (0, json.dumps([{"name": "p1", "version": "1.0", "enabled": False}]), ""),
            ("conversations", "list"): (0, "Saved conversations: 48 (total 214.0 MB)\n\nID  SIZE\n", ""),
            ("remote-control", "status"): (0, "Daemon status: inactive\n", ""),
        }
        snap = await self.make().snapshot()
        self.assertEqual(snap["version"], "1.5.30")
        names = [s["name"] for s in snap["mcp"]]
        self.assertEqual(names, ["home-assistant", "secret", "github"])
        secret = snap["mcp"][1]
        self.assertFalse(secret["enabled"])
        self.assertNotIn("abcdefghij", secret["target"])
        self.assertNotIn("key=1", secret["target"])
        self.assertEqual(snap["mcp"][2]["target"], "npx -y @github/mcp-server")
        self.assertEqual(snap["plugins"], [{"name": "p1", "version": "1.0", "source": "", "description": "", "enabled": False}])
        self.assertEqual(snap["conversations"], {"count": 48, "size": "214.0 MB"})
        self.assertFalse(snap["remote"]["active"])
        self.assertEqual(
            snap["notify_services"],
            [
                {
                    "slug": "mobile_app_pixel_8",
                    "service": "notify.mobile_app_pixel_8",
                    "name": "Mobile app · Pixel 8",
                    "description": "Send a notification to Pixel 8",
                },
                {
                    "slug": "notify",
                    "service": "notify.notify",
                    "name": "All notify services",
                    "description": "",
                },
                {
                    "slug": "persistent_notification",
                    "service": "notify.persistent_notification",
                    "name": "Home Assistant notifications",
                    "description": "",
                },
            ],
        )
        self.assertEqual(snap["errors"], {})

    async def test_remote_control_parses_background_process_status(self) -> None:
        self.runner.replies = {
            ("remote-control", "status"): (
                0,
                "Daemon status: active (background process, PID 4242)\n"
                "Instance name: dev-server (find it at https://antigravity.google.com)\n"
                "Signed in as: user@example.com\n",
                "",
            ),
        }
        snap = await self.make().snapshot()
        self.assertEqual(snap["remote"], {"active": True, "status": "active", "instance": "dev-server"})
        self.assertEqual(snap["errors"], {})

        self.runner.replies = {
            ("remote-control", "status"): (
                0,
                "Daemon status: active\n"
                "Instance name: not assigned yet; the daemon generates one on its first start.\n",
                "",
            ),
        }
        remote = await self.make().remote_control()
        self.assertEqual(remote, {"active": True, "status": "active", "instance": ""})

    async def test_snapshot_reports_cli_errors_per_section(self) -> None:
        self.runner.replies = {("mcp", "list"): (1, "", "boom")}
        snap = await self.make().snapshot()
        self.assertEqual(snap["mcp"], [])
        self.assertIn("boom", snap["errors"]["mcp"])

    async def test_actions_build_exact_argument_lists(self) -> None:
        mgr = self.make()
        await mgr.run_action("mcp_disable", {"name": "github"})
        await mgr.run_action("mcp_add", {"name": "api", "target": "https://example.com/mcp", "headers": ["Authorization: Bearer x"]})
        await mgr.run_action("mcp_add", {"name": "gh", "target": "docker run -i ghcr.io/github/mcp", "env": ["GITHUB_TOKEN=abc"]})
        await mgr.run_action("conversations_clean", {"olderThan": "30d"})
        await mgr.run_action("remote_start")
        self.assertEqual(
            self.runner.calls,
            [
                ["agy", "mcp", "disable", "github"],
                ["agy", "mcp", "add", "--header", "Authorization: Bearer x", "api", "https://example.com/mcp"],
                ["agy", "mcp", "add", "--env", "GITHUB_TOKEN=abc", "gh", "--", "docker", "run", "-i", "ghcr.io/github/mcp"],
                ["agy", "conversations", "clean", "--older-than", "30d", "--yes"],
                ["agy", "remote-control", "start"],
            ],
        )

    async def test_actions_reject_bad_input(self) -> None:
        mgr = self.make()
        for action, args in [
            ("mcp_remove", {"name": "../etc"}),
            ("mcp_remove", {"name": "--all"}),
            ("plugin_enable", {"name": "a b"}),
            ("conversations_clean", {"olderThan": "1s"}),
            ("plugin_install", {"path": "relative"}),
            ("mcp_add", {"name": "x", "target": "https://a", "headers": ["bad header"]}),
            ("rm_everything", {}),
        ]:
            with self.subTest(action=action):
                with self.assertRaises(SettingsError):
                    await mgr.run_action(action, args)
        self.assertEqual(self.runner.calls, [])

    async def test_mcp_add_gates_stdio_when_terminal_tab_disabled(self) -> None:
        self.options.write_text(json.dumps({"enable_terminal_tab": False}))
        mgr = self.make()
        with self.assertRaises(SettingsError):
            await mgr.run_action("mcp_add", {"name": "gh", "target": "npx -y @github/mcp-server"})
        await mgr.run_action("mcp_add", {"name": "api", "target": "https://example.com/mcp"})
        self.assertEqual(self.runner.calls, [["agy", "mcp", "add", "api", "https://example.com/mcp"]])

    async def test_failed_cli_call_raises_with_redacted_message(self) -> None:
        self.runner.replies = {("mcp", "remove"): (1, "", "Authorization: Bearer abc123 rejected")}
        with self.assertRaises(SettingsError) as ctx:
            await self.make().run_action("mcp_remove", {"name": "x"})
        self.assertNotIn("abc123", str(ctx.exception))

    # -- harness -----------------------------------------------------------

    def test_harness_lists_skills_rules_and_hooks(self) -> None:
        cfg = self.home / ".gemini" / "config"
        (cfg / "skills" / "ha-automations").mkdir(parents=True)
        (cfg / "skills" / "ha-automations" / "SKILL.md").write_text("---\nname: ha-automations\ndescription: Build automations\n---\nBody")
        (cfg / "rules").mkdir()
        (cfg / "rules" / "ha-yaml-standards.md").write_text("x")
        (cfg / "hooks.json").write_text(json.dumps({"ha-pre-edit-safety": {"PreToolUse": [{"matcher": "edit_file|write_file", "hooks": []}]}}))
        h = self.make().harness()
        self.assertEqual(h["skills"], [{"name": "ha-automations", "description": "Build automations"}])
        self.assertEqual(h["rules"], ["ha-yaml-standards"])
        self.assertEqual(h["hooks"], [{"name": "ha-pre-edit-safety", "events": [{"event": "PreToolUse", "matcher": "edit_file|write_file"}]}])

    def test_mask_url(self) -> None:
        self.assertEqual(_mask_url("http://supervisor/core/api/mcp"), "http://supervisor/core/api/mcp")
        self.assertEqual(_mask_url("http://10.0.0.1:9583/private_-c4FrEDdzU-93O8NorpOWA?x=1"), "http://10.0.0.1:9583/…")


class SettingsWebSocketCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_commands_reply_with_result_and_state(self) -> None:
        import server

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mgr = SettingsManager(home=tmp.name, options_path=Path(tmp.name) / "o.json", supervisor_token="", runner=FakeRunner(), http_post=FakePoster())
        sent: list[dict] = []

        async def send_json(payload: dict) -> None:
            sent.append(payload)

        async def broadcast(_payload: dict) -> None:
            return None

        await server._dispatch_ws_command(None, None, broadcast, send_json, {"type": "settings_update", "scope": "agy", "patch": {"allowNonWorkspaceAccess": True}}, mgr)
        self.assertEqual([m["type"] for m in sent], ["settings_result", "settings_state"])
        self.assertTrue(sent[0]["ok"])
        self.assertTrue(sent[1]["settings"]["agy"]["allowNonWorkspaceAccess"])

        sent.clear()
        await server._dispatch_ws_command(None, None, broadcast, send_json, {"type": "settings_update", "scope": "addon", "patch": {"enable_ha_mcp": False}}, mgr)
        self.assertFalse(sent[0]["ok"])
        self.assertIn("Home Assistant", sent[0]["message"])

        sent.clear()
        await server._dispatch_ws_command(None, None, broadcast, send_json, {"type": "settings_get"}, mgr)
        self.assertEqual([m["type"] for m in sent], ["settings_state"])


if __name__ == "__main__":
    unittest.main()
