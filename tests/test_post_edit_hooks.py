"""Tests for post-edit validation hooks (PostToolUse check + PreInvocation report)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOKS_DIR = ROOT / "antigravity-mobile" / "harness" / "hooks"
CHECK_HOOK = HOOKS_DIR / "post_edit_check.sh"
REPORT_HOOK = HOOKS_DIR / "post_edit_report.sh"
HOOKS_JSON = ROOT / "antigravity-mobile" / "harness" / "hooks.json"


class PostEditHookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "checks.jsonl"
        self.env = {**os.environ, "HA_POST_EDIT_STATE": str(self.state)}

    def _run(self, script: Path, stdin: dict | str) -> subprocess.CompletedProcess[str]:
        payload = stdin if isinstance(stdin, str) else json.dumps(stdin)
        return subprocess.run(
            ["bash", str(script)],
            input=payload,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def _check(self, path: Path) -> None:
        res = self._run(CHECK_HOOK, {"toolCall": {"args": {"TargetFile": str(path)}}})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "{}")

    def _report(self) -> dict:
        res = self._run(REPORT_HOOK, "{}")
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_scripts_have_valid_syntax_and_are_registered(self) -> None:
        for script in (CHECK_HOOK, REPORT_HOOK):
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Syntax error in {script}: {res.stderr}")
        hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
        self.assertEqual(hooks["ha-post-edit-validate"]["PostToolUse"][0]["hooks"][0]["command"], "/root/.gemini/config/hooks/post_edit_check.sh")
        pre = hooks["ha-post-edit-report"]["PreInvocation"][0]
        self.assertEqual(pre["command"], "/root/.gemini/config/hooks/post_edit_report.sh")
        self.assertEqual(pre["timeout"], 10)

    def test_valid_yaml_with_ha_tags_and_valid_json_queue_nothing(self) -> None:
        yaml_file = self.root / "automation.yaml"
        yaml_file.write_text(
            "alias: Test\n"
            "triggers:\n"
            "  - trigger: state\n"
            "    entity_id: !secret some_entity\n"
            "packages: !include_dir_merge_named packages\n",
            encoding="utf-8",
        )
        json_file = self.root / "lovelace.json"
        json_file.write_text('{"title": "Home"}\n', encoding="utf-8")
        self._check(yaml_file)
        self._check(json_file)
        self.assertFalse(self.state.exists() and self.state.read_text(encoding="utf-8").strip())
        out = self._report()
        self.assertFalse(out.get("injectSteps"))

    def test_broken_yaml_and_json_are_reported_once(self) -> None:
        broken_yaml = self.root / "automations.yaml"
        broken_yaml.write_text("alias: [unclosed\n  - trigger: state\n", encoding="utf-8")
        broken_json = self.root / "lovelace.json"
        broken_json.write_text('{"title": "Home",\n', encoding="utf-8")

        self._check(broken_yaml)
        self._check(broken_json)

        out = self._report()
        steps = out.get("injectSteps") or []
        self.assertEqual(len(steps), 1)
        injected = steps[0]["systemMessage"]["systemMessage"]
        self.assertIn(str(broken_yaml), injected)
        self.assertIn(str(broken_json), injected)
        self.assertIn("validation", injected.lower())

        # Queued problems are consumed and are not reported again
        again = self._report()
        self.assertFalse(again.get("injectSteps"))

    def test_non_edited_or_unknown_files_do_not_fail_the_tool_result(self) -> None:
        # No toolCall (PostToolUse also fires on non-tool steps)
        self.assertEqual(self._run(CHECK_HOOK, {"toolCall": None}).stdout.strip(), "{}")
        # Missing file
        self._check(self.root / "missing.yaml")
        # Non-YAML/JSON file with arbitrary content
        py_file = self.root / "broken.py"
        py_file.write_text("def (:\n", encoding="utf-8")
        self._check(py_file)
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
