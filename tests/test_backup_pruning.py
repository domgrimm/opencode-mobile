"""Tests for pre-edit backups: config toggle and 14-day retention pruning."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "antigravity-mobile" / "harness" / "hooks" / "pre_edit_backup.sh"


class BackupPruningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.backups = self.root / "backups"
        self.backups.mkdir()
        self.target = self.root / "automations.yaml"
        self.target.write_text("alias: test\n", encoding="utf-8")

    def _run_hook(self, *, auto_backup: str = "true") -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "HA_BACKUP_ROOT": str(self.backups),
            "HA_AUTO_BACKUP": auto_backup,
        }
        return subprocess.run(
            ["bash", str(HOOK)],
            input=json.dumps({"toolCall": {"args": {"TargetFile": str(self.target)}}}),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_old_backups_are_pruned_and_new_backup_created(self) -> None:
        old_bak = self.backups / "2020-01-01" / "010101_old.bak"
        old_bak.parent.mkdir()
        old_bak.write_text("old\n", encoding="utf-8")
        old_time = time.time() - 20 * 24 * 3600
        os.utime(old_bak, (old_time, old_time))

        recent_bak = self.backups / "recent.bak"
        recent_bak.write_text("recent\n", encoding="utf-8")

        old_other = self.backups / "old-notes.txt"
        old_other.write_text("keep me\n", encoding="utf-8")
        os.utime(old_other, (old_time, old_time))

        res = self._run_hook(auto_backup="true")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), {"decision": "allow"})

        self.assertFalse(old_bak.exists(), "backup older than 14 days should be pruned")
        self.assertTrue(recent_bak.exists(), "recent backup should be kept")
        self.assertTrue(old_other.exists(), "non-backup files should not be deleted")

        created = [p for p in self.backups.rglob("*.bak") if p.name.endswith("_automations.yaml.bak") or "automations.yaml" in p.name]
        self.assertTrue(created, "a new timestamped backup should be created")
        self.assertEqual(created[0].read_text(encoding="utf-8"), "alias: test\n")

    def test_auto_backup_off_skips_backup_and_pruning(self) -> None:
        old_bak = self.backups / "old.bak"
        old_bak.write_text("old\n", encoding="utf-8")
        old_time = time.time() - 20 * 24 * 3600
        os.utime(old_bak, (old_time, old_time))

        res = self._run_hook(auto_backup="false")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), {"decision": "allow"})
        self.assertTrue(old_bak.exists())
        self.assertEqual([p for p in self.backups.rglob("*.bak")], [old_bak])

    def test_sensitive_files_are_never_copied(self) -> None:
        secrets = self.root / "secrets.yaml"
        secrets.write_text("token: abc\n", encoding="utf-8")
        env = {**os.environ, "HA_BACKUP_ROOT": str(self.backups), "HA_AUTO_BACKUP": "true"}
        res = subprocess.run(
            ["bash", str(HOOK)],
            input=json.dumps({"toolCall": {"args": {"TargetFile": str(secrets)}}}),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([p for p in self.backups.rglob("*.bak")], [])


if __name__ == "__main__":
    unittest.main()
