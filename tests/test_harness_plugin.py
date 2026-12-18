"""Static checks for the ha-harness OpenCode plugin, harness content and scripts."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOBILE = ROOT / "opencode-mobile"
PLUGIN = MOBILE / "harness" / "ha-harness" / "index.ts"
HARNESS = MOBILE / "harness" / "ha"


class HarnessPluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.plugin = PLUGIN.read_text(encoding="utf-8")

    def test_plugin_file_and_import(self) -> None:
        self.assertTrue(PLUGIN.is_file())
        self.assertIn('import { Plugin } from "@opencode/plugin"', self.plugin)
        self.assertIn("Plugin.define", self.plugin)
        self.assertRegex(self.plugin, r'id:\s*"ha-harness"')
        self.assertNotIn("node_modules", self.plugin)

    def test_hooks_registered(self) -> None:
        for needle in (
            'ctx.tool.hook("execute.before"',
            'ctx.tool.hook("execute.after"',
            'ctx.permission.hook("evaluate"',
            'ctx.tool.transform(',
            'ctx.command.transform(',
            'ctx.session.hook("prompt"',
            "ctx.session.prompt({",
            "ctx.permission.assert(",
        ):
            self.assertIn(needle, self.plugin)
        # Each hook body is guarded so a failure never blocks normal work.
        self.assertGreaterEqual(self.plugin.count("catch ("), 10)

    def test_tools_and_permission_actions(self) -> None:
        self.assertIn('name: "ha_api"', self.plugin)
        self.assertIn('name: "ha_supervisor"', self.plugin)
        self.assertIn('action: "ha_api"', self.plugin)
        self.assertIn('action: "ha_supervisor"', self.plugin)
        self.assertIn("SUPERVISOR_TOKEN", self.plugin)
        self.assertIn("http://supervisor/core", self.plugin)
        self.assertIn("http://supervisor/addons", self.plugin)
        self.assertIn("http://supervisor/backups", self.plugin)
        self.assertIn("/api/services/", self.plugin)
        self.assertIn("/api/states/", self.plugin)

    def test_commands_registered(self) -> None:
        for name in ("ha-status", "ha-errors", "ha-validate", "ha-reload", "ha-backup"):
            self.assertRegex(self.plugin, rf'name:\s*"{name}"')

    def test_backup_validation_and_guardrails(self) -> None:
        for needle in (
            "secrets.yaml",
            ".storage",
            "core.",
            "auth",
            "opencode_password",
            "options.json",
            "HA_BACKUP_RETENTION_DAYS",
            "HA_AUTO_BACKUP",
            "HA_BACKUP_ROOT",
            "0o077",
            "yamllint",
            "HA_POST_EDIT_HACHECK",
            '["core", "check"]',
            "you just edited",
        ):
            self.assertIn(needle, self.plugin)
        self.assertIn('EDIT_TOOLS = new Set(["edit", "write", "patch", "apply_patch"])', self.plugin)

    def test_permission_hook_never_lowers_effect(self) -> None:
        self.assertIn('if (event.effect === "deny") return', self.plugin)
        self.assertIn('if (event.effect === "allow")', self.plugin)
        self.assertIn('event.effect = "ask"', self.plugin)
        self.assertNotIn('event.effect = "allow"', self.plugin)

    def test_harness_content_moved(self) -> None:
        instructions = (HARNESS / "instructions.md").read_text(encoding="utf-8")
        skills = sorted((HARNESS / "skills").glob("ha-*/SKILL.md"))
        self.assertEqual(len(skills), 6)
        for needle in ("ha-harness", "ha_api", "ha_supervisor", "/ha-status", "/ha-errors", "/ha-validate", "/ha-reload", "/ha-backup", "permission"):
            self.assertIn(needle, instructions)
        for needle in ("BypassSandbox", "run_command", "GEMINI.md"):
            self.assertNotIn(needle, instructions)
        for old in ("hooks", "hooks.json", "GEMINI.md", "rules", "skills"):
            self.assertFalse((MOBILE / "harness" / old).exists(), f"old harness path still exists: {old}")

    def test_startup_and_service_scripts(self) -> None:
        init_script = (MOBILE / "rootfs/etc/cont-init.d/00-setup-opencode.sh").read_text(encoding="utf-8")
        for exported in (
            "OPENCODE_PASSWORD",
            "OC_PASSWORD",
            "SUPERVISOR_TOKEN",
            "OC_WORK_DIR",
            "HA_AUTO_BACKUP",
            "HA_BACKUP_RETENTION_DAYS",
            "HA_POST_EDIT_HACHECK",
            "ENABLE_HA_MCP",
            "OC_ENABLE_TERMINAL",
            "OC_PER_USER_CHATS",
            "OC_ALLOWED_NON_ADMIN_USERS",
        ):
            self.assertIn(f"export {exported}=", init_script)
        for path in ("/data/.config/opencode", "/data/.local/share/opencode", "/data/.cache/opencode", "/data/.local/state/opencode"):
            self.assertIn(path, init_script)
        self.assertIn("/data/backups", init_script)
        self.assertIn("oc_config.py", init_script)
        self.assertIn("http://supervisor/core/api/mcp", init_script)
        self.assertIn("allowed_apps", init_script)
        for opt in (
            "opencode_auto_update",
            "working_directory",
            "execution_mode",
            "allow_full_auto",
            "enable_safety_hooks",
            "auto_backup_before_edit",
            "backup_retention_days",
            "ha_mcp",
            "enable_ha_mcp",
            "enable_terminal_tab",
            "per_user_chats",
            "allowed_non_admin_users",
        ):
            self.assertIn(opt, init_script)
        self.assertFalse((MOBILE / "rootfs/etc/cont-init.d/00-setup-antigravity.sh").exists())

        run_script = (MOBILE / "rootfs/etc/services.d/opencode/run").read_text(encoding="utf-8")
        self.assertIn("/etc/profile.d/opencode-ha.sh", run_script)
        self.assertIn("exec opencode serve --hostname 127.0.0.1 --port 4096", run_script)
        self.assertRegex(run_script, r'cd "\$\{WORK_DIR\}"')


if __name__ == "__main__":
    unittest.main()
