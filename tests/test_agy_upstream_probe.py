import importlib.util
import json
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PROBE_PATH = REPO_ROOT / ".github" / "scripts" / "probe_agy_upstream.py"
BASELINE_PATH = REPO_ROOT / ".github" / "agy-baseline.json"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "watch-agy-upstream.yml"


def _load_probe_module():
    spec = importlib.util.spec_from_file_location("probe_agy_upstream", PROBE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


probe = _load_probe_module()


class TestAgyUpstreamProbe(unittest.TestCase):
    def test_parse_cli_help_flags_and_subcommands(self):
        sample = """Usage of agy:
  --add-dir     Add a directory to the workspace
  --model       Model for the current CLI session
  -p            Short alias for --print

Available subcommands:
  acp           Start the Agent Client Protocol (ACP) stdio server
  usage         Show account quota usage
"""
        parsed = probe.parse_cli_help(sample)
        self.assertEqual(
            parsed["flags"],
            {
                "--add-dir": "Add a directory to the workspace",
                "--model": "Model for the current CLI session",
                "-p": "Short alias for --print",
            },
        )
        self.assertEqual(
            parsed["subcommands"],
            {
                "acp": "Start the Agent Client Protocol (ACP) stdio server",
                "usage": "Show account quota usage",
            },
        )

    def test_extract_new_changelog_slices_only_newer_versions(self):
        changelog = """1.5.34:
· Added session/export RPC to agy acp for exporting transcripts.
· Minor terminal color tweak.

1.5.33:
· Added PDF page range hints for attachments.

1.5.32:
· Old baseline change that should not be included.
"""
        sections, truncated = probe.extract_new_changelog(changelog, "1.5.32")
        self.assertFalse(truncated)
        self.assertEqual([v for v, _ in sections], ["1.5.34", "1.5.33"])

        highlights = probe.extract_relevant_changelog_bullets(sections)
        self.assertEqual(len(highlights), 2)
        self.assertIn("[1.5.34]", highlights[0])
        self.assertIn("session/export", highlights[0])
        self.assertIn("[1.5.33]", highlights[1])
        self.assertIn("PDF", highlights[1])

    def test_compute_diff_and_render_issue_markdown(self):
        baseline = {
            "schemaVersion": 1,
            "version": "1.5.32",
            "acp": {
                "protocolVersion": 1,
                "agentCapabilities": {
                    "promptCapabilities": {"image": True, "audio": True},
                    "sessionCapabilities": {"fork": {}, "list": {}},
                    "_meta": {"antigravity": {"tier": True}},
                },
                "authMethods": [{"id": "oauth-personal", "name": "Google", "description": "Login"}],
            },
            "cli": {
                "flags": {"--model": "Model"},
                "subcommands": {"acp": "ACP server", "usage": "Quota"},
            },
            "acpCliFlags": {"--stdio": "Stdio"},
        }
        current = {
            "schemaVersion": 1,
            "version": "1.5.33",
            "acp": {
                "protocolVersion": 1,
                "agentCapabilities": {
                    "promptCapabilities": {"image": True, "audio": True, "video": True},
                    "sessionCapabilities": {"fork": {}, "list": {}, "archive": {}},
                    "_meta": {"antigravity": {"tier": True, "costTracking": True}},
                },
                "authMethods": [{"id": "oauth-personal", "name": "Google", "description": "Login"}],
            },
            "cli": {
                "flags": {"--model": "Model", "--fast": "Fast mode"},
                "subcommands": {"acp": "ACP server", "usage": "Quota", "export": "Export chat"},
            },
            "acpCliFlags": {"--stdio": "Stdio", "--max-sessions": "Session cap"},
        }
        changelog = "1.5.33:\n· Added session/archive and video prompt support in agy acp.\n\n1.5.32:\n· Baseline.\n"

        diff = probe.compute_diff(baseline, current, changelog_text=changelog)
        self.assertTrue(diff["version_changed"])
        self.assertTrue(diff["has_surface_changes"])

        added_cap_paths = [e["path"] for e in diff["acp_capabilities"]["added"]]
        self.assertIn("promptCapabilities.video", added_cap_paths)
        self.assertIn("sessionCapabilities.archive", added_cap_paths)
        self.assertIn("_meta.antigravity.costTracking", added_cap_paths)

        self.assertEqual([e["name"] for e in diff["cli_subcommands"]["added"]], ["export"])
        self.assertEqual([e["name"] for e in diff["cli_flags"]["added"]], ["--fast"])
        self.assertEqual([e["name"] for e in diff["acp_cli_flags"]["added"]], ["--max-sessions"])

        md = probe.render_issue_markdown(diff)
        self.assertIn("<!-- agy-upstream:", md)
        self.assertIn("`1.5.32` → `1.5.33`", md)
        self.assertIn("promptCapabilities.video", md)
        self.assertIn("sessionCapabilities.archive", md)
        self.assertIn("`agy export`", md)
        self.assertIn("`--max-sessions`", md)
        self.assertIn("Refresh `.github/agy-baseline.json` to `1.5.33`", md)

    def test_committed_baseline_and_workflow_are_valid(self):
        self.assertTrue(BASELINE_PATH.exists(), "Baseline snapshot must exist")
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(baseline.get("schemaVersion"), 1)
        self.assertRegex(str(baseline.get("version", "")), r"^\d+\.\d+\.\d+")
        self.assertIn("agentCapabilities", baseline.get("acp", {}))
        self.assertIn("acp", baseline.get("cli", {}).get("subcommands", {}))

        self.assertTrue(WORKFLOW_PATH.exists(), "Watcher workflow must exist")
        wf = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
        self.assertEqual(wf.get("permissions"), {"contents": "read", "issues": "write"})
        triggers = wf.get("on") or wf.get(True)
        self.assertIn("schedule", triggers)
        self.assertIn("workflow_dispatch", triggers)


if __name__ == "__main__":
    unittest.main()
