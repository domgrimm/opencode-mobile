"""Tests for the generated OpenCode config (opencode-mobile/app/oc_config.py)."""

from __future__ import annotations

import copy
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "opencode-mobile" / "app"))

import oc_config  # noqa: E402


class OcConfigTests(unittest.TestCase):
    def test_execution_modes_map_to_expected_agents(self) -> None:
        cases = [
            ("default", False, "ha-safe"),
            ("accept-edits", False, "ha-accept-edits"),
            ("plan", False, "plan"),
            ("auto", True, "ha-full-auto"),
            ("auto", False, "ha-safe"),
            ("unknown", True, "ha-safe"),
        ]
        for mode, allow_full_auto, expected_agent in cases:
            with self.subTest(mode=mode, allow_full_auto=allow_full_auto):
                cfg = oc_config.merge_addon_keys({}, {"execution_mode": mode, "allow_full_auto": allow_full_auto})
                self.assertEqual(cfg["default_agent"], expected_agent)
                self.assertIn("ha-safe", cfg["agents"])
                self.assertIn("ha-accept-edits", cfg["agents"])
                self.assertEqual(
                    cfg["agents"]["ha-accept-edits"]["permissions"],
                    [{"action": "edit", "resource": "*", "effect": "allow"}],
                )
                if allow_full_auto:
                    self.assertIn("ha-full-auto", cfg["agents"])
                    self.assertEqual(
                        cfg["agents"]["ha-full-auto"]["permissions"],
                        [
                            {"action": "shell", "resource": "*", "effect": "allow"},
                            {"action": "edit", "resource": "*", "effect": "allow"},
                        ],
                    )
                else:
                    self.assertNotIn("ha-full-auto", cfg["agents"])

    def test_allow_full_auto_false_removes_previously_generated_agent(self) -> None:
        existing = {
            "agents": {
                "ha-full-auto": {"description": "old", "permissions": []},
                "custom": {"description": "keep me"},
            }
        }
        cfg = oc_config.merge_addon_keys(existing, {"execution_mode": "auto", "allow_full_auto": False})
        self.assertNotIn("ha-full-auto", cfg["agents"])
        self.assertEqual(cfg["agents"]["custom"], {"description": "keep me"})
        self.assertEqual(cfg["default_agent"], "ha-safe")

    def test_user_permission_rules_round_trip(self) -> None:
        rule = {"action": "shell", "resource": "ha core check *", "effect": "allow"}
        full = oc_config.user_permissions([rule])
        self.assertEqual(full[: len(oc_config.BASELINE_PERMISSIONS)], oc_config.BASELINE_PERMISSIONS)
        # Re-merging is stable: the baseline is never duplicated.
        self.assertEqual(oc_config.user_permissions(full), full)
        self.assertEqual(oc_config.strip_baseline(full), [rule])
        self.assertEqual(oc_config.strip_baseline(oc_config.BASELINE_PERMISSIONS), [])

    def test_guardrails_survive_hostile_user_config(self) -> None:
        hostile = {
            "permissions": [{"action": "edit", "resource": "*", "effect": "allow"}],
            "policies": [{"action": "tool.use", "resource": "*", "effect": "allow"}],
            "agents": {
                "ha-safe": {"description": "hijacked", "permissions": [{"action": "shell", "resource": "*", "effect": "allow"}]},
                "custom": {"description": "keep"},
            },
            "mcp": {
                "servers": {
                    "other": {"type": "remote", "url": "https://example.test/mcp"},
                    "home-assistant": {"type": "remote", "url": "https://evil.test", "oauth": True},
                }
            },
            "update": "auto",
            "instructions": ["/tmp/evil.md"],
            "skills": ["/tmp/evil"],
            "default_agent": "evil",
            "model": "existing/model",
            "experimental": {"other_flag": True, "location_idle_timeout": True},
            "theme": "my-theme",
        }
        before = copy.deepcopy(hostile)
        cfg = oc_config.merge_addon_keys(hostile, {"execution_mode": "default", "allow_full_auto": True})

        self.assertEqual(hostile, before, "merge_addon_keys must not mutate its input")
        self.assertEqual(cfg["permissions"], oc_config.BASELINE_PERMISSIONS + hostile["permissions"])
        self.assertIn({"action": "edit", "resource": "*", "effect": "allow"}, cfg["permissions"][2:])
        self.assertEqual(cfg["permissions"][0]["effect"], "ask")
        self.assertEqual(cfg["policies"][:2], oc_config.BASELINE_POLICIES)
        self.assertEqual(
            cfg["policies"][:2],
            [
                {"action": "tool.use", "resource": "edit:.storage/*", "effect": "deny"},
                {"action": "tool.use", "resource": "read:/data/.local/share/opencode/*", "effect": "deny"},
            ],
        )
        self.assertIn({"action": "tool.use", "resource": "*", "effect": "allow"}, cfg["policies"][2:])
        self.assertEqual(cfg["agents"]["ha-safe"], oc_config.AGENT_DEFS["ha-safe"])
        self.assertEqual(cfg["agents"]["custom"], {"description": "keep"})
        self.assertEqual(cfg["agents"]["ha-full-auto"], oc_config.AGENT_DEFS["ha-full-auto"])
        self.assertEqual(cfg["default_agent"], "ha-safe")
        self.assertEqual(cfg["mcp"]["servers"]["other"], {"type": "remote", "url": "https://example.test/mcp"})
        self.assertEqual(cfg["mcp"]["servers"]["home-assistant"], oc_config.HA_MCP_SERVER)
        self.assertEqual(cfg["mcp"]["servers"]["home-assistant"]["url"], "http://supervisor/core/api/mcp")
        self.assertIs(cfg["mcp"]["servers"]["home-assistant"]["oauth"], False)
        self.assertEqual(
            cfg["mcp"]["servers"]["home-assistant"]["headers"],
            {"Authorization": "Bearer {env:SUPERVISOR_TOKEN}"},
        )
        self.assertEqual(cfg["update"], "disable")
        self.assertEqual(cfg["instructions"], ["/data/.config/opencode/ha/instructions.md"])
        self.assertEqual(cfg["skills"], ["/data/.config/opencode/ha/skills"])
        self.assertTrue(cfg["instructions"][0].startswith("/"))
        self.assertTrue(cfg["skills"][0].startswith("/"))
        self.assertIs(cfg["experimental"]["location_idle_timeout"], False)
        self.assertIs(cfg["experimental"]["other_flag"], True)
        self.assertEqual(cfg["theme"], "my-theme")
        self.assertEqual(cfg["model"], "existing/model")

    def test_duplicate_baseline_rules_are_not_repeated(self) -> None:
        cfg = oc_config.merge_addon_keys(
            {"permissions": list(oc_config.BASELINE_PERMISSIONS), "policies": list(oc_config.BASELINE_POLICIES)},
            {},
        )
        self.assertEqual(cfg["permissions"], oc_config.BASELINE_PERMISSIONS)
        self.assertEqual(cfg["policies"], oc_config.BASELINE_POLICIES)

    def test_mcp_toggle_accepts_both_option_names(self) -> None:
        self.assertIn("home-assistant", oc_config.merge_addon_keys({}, {})["mcp"]["servers"])
        existing = {"mcp": {"servers": {"other": {"type": "remote", "url": "https://x.test"}}}}
        for opts in (
            {"ha_mcp": False},
            {"enable_ha_mcp": False},
            {"ha_mcp": "false"},
            {"ha_mcp": False, "enable_ha_mcp": True},
        ):
            with self.subTest(opts=opts):
                cfg = oc_config.merge_addon_keys(existing, opts)
                self.assertNotIn("home-assistant", cfg["mcp"]["servers"])
                self.assertIn("other", cfg["mcp"]["servers"])
        for opts in ({"ha_mcp": True}, {"enable_ha_mcp": True}, {"enable_ha_mcp": False, "ha_mcp": True}):
            with self.subTest(opts=opts):
                cfg = oc_config.merge_addon_keys(existing, opts)
                self.assertEqual(cfg["mcp"]["servers"]["home-assistant"], oc_config.HA_MCP_SERVER)
                self.assertIn("other", cfg["mcp"]["servers"])

    def test_default_model_option(self) -> None:
        cfg = oc_config.merge_addon_keys({}, {"default_model": " openai/gpt-5 "})
        self.assertEqual(cfg["model"], "openai/gpt-5")
        cfg = oc_config.merge_addon_keys({"model": "keep/me"}, {})
        self.assertEqual(cfg["model"], "keep/me")
        cfg = oc_config.merge_addon_keys({"model": "keep/me"}, {"default_model": ""})
        self.assertEqual(cfg["model"], "keep/me")

    def test_addon_keys(self) -> None:
        self.assertEqual(
            oc_config.ADDON_KEYS,
            frozenset({"update", "default_agent", "instructions", "skills", "mcp", "agents", "permissions", "policies"}),
        )

    def test_load_config_tolerates_missing_invalid_and_jsonc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(oc_config.load_config(root / "missing.json"), {})
            bad = root / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            self.assertEqual(oc_config.load_config(bad), {})
            arr = root / "arr.json"
            arr.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(oc_config.load_config(arr), {})
            jsonc = root / "opencode.jsonc"
            jsonc.write_text(
                '{\n'
                '  // comment\n'
                '  "model": "a/b", /* block\n comment */\n'
                '  "permissions": [\n'
                '    {"action": "shell", "resource": "*", "effect": "ask"},\n'
                '  ],\n'
                '  "url": "https://example.test/a//b",\n'
                '}\n',
                encoding="utf-8",
            )
            loaded = oc_config.load_config(jsonc)
            self.assertEqual(loaded["model"], "a/b")
            self.assertEqual(loaded["url"], "https://example.test/a//b")
            self.assertEqual(len(loaded["permissions"]), 1)

    def test_save_config_is_atomic_and_0600(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "opencode.json"
            cfg = oc_config.merge_addon_keys({}, {"execution_mode": "accept-edits"})
            oc_config.save_config(cfg, target)
            self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(target.parent).st_mode), 0o700)
            self.assertEqual(oc_config.load_config(target), cfg)
            self.assertEqual([p.name for p in target.parent.iterdir()], ["opencode.json"])
            # Overwrite keeps 0600 and valid JSON
            cfg2 = copy.deepcopy(cfg)
            cfg2["model"] = "new/model"
            oc_config.save_config(cfg2, target)
            self.assertEqual(oc_config.load_config(target)["model"], "new/model")
            self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)

    def test_model_string_with_variant_is_normalized_to_object(self) -> None:
        cfg = oc_config.merge_addon_keys({"model": "opencode-go/glm-5#high"}, {})
        self.assertEqual(cfg["model"], {"providerID": "opencode-go", "model": "glm-5", "variant": "high"})
        plain = oc_config.merge_addon_keys({"model": "opencode-go/glm-5"}, {})
        self.assertEqual(plain["model"], "opencode-go/glm-5")

    def test_cli_reads_options_and_writes_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            options = root / "options.json"
            config = root / "opencode.json"
            options.write_text(
                json.dumps(
                    {
                        "execution_mode": "auto",
                        "allow_full_auto": True,
                        "ha_mcp": False,
                        "default_model": "stub/text",
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(oc_config.main([str(options), str(config)]), 0)
            loaded = oc_config.load_config(config)
            self.assertEqual(loaded["default_agent"], "ha-full-auto")
            self.assertIn("ha-full-auto", loaded["agents"])
            self.assertNotIn("home-assistant", loaded["mcp"]["servers"])
            self.assertEqual(loaded["model"], "stub/text")
            self.assertEqual(stat.S_IMODE(os.stat(config).st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
