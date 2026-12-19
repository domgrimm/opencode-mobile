"""Tests for admin-only Home Assistant backups (list + create)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(str(_FALLBACK))

import server  # noqa: E402
from app_integrations import AppIntegrationManager  # noqa: E402
from settings_manager import SettingsError, SettingsManager  # noqa: E402


class FakeOCApi:
    async def __call__(self, method: str, path: str, body):
        if path == "/api/info":
            return 200, {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}}
        if path == "/api/model":
            return 200, {"data": []}
        if path in ("/api/mcp", "/api/plugin", "/api/skill", "/api/command", "/api/session?limit=500", "/api/session/active"):
            return 200, {"data": []}
        if path.startswith("/api/experimental/"):
            return 200, {"data": {}}
        return 200, {}


class FakePoster:
    def __init__(self, status: int = 200, body=None) -> None:
        self.status = status
        self.body = {"data": {"slug": "abc123"}} if body is None else body
        self.calls: list[tuple[str, dict | None]] = []

    async def __call__(self, path: str, payload: dict | None):
        self.calls.append((path, payload))
        return self.status, self.body


SUPERVISOR_BACKUPS = {
    "data": {
        "backups": [
            {
                "slug": "old",
                "name": "Old full",
                "date": "2026-01-02T03:04:05",
                "type": "full",
                "size": 1024,
                "protected": False,
                "location": None,
                "content": {"homeassistant": True},
            },
            {
                "slug": "new",
                "name": "New full",
                "date": "2026-12-19T10:00:00",
                "type": "full",
                "size": 2048,
                "protected": True,
                "location": None,
            },
            {
                "slug": "partial",
                "name": "Partial",
                "date": "2026-06-01T00:00:00",
                "type": "partial",
                "protected": False,
            },
        ],
        "cached": False,
    }
}


class BackupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.options = self.root / "options.json"
        self.options.write_text("{}", encoding="utf-8")
        self.get_body = SUPERVISOR_BACKUPS
        self.get_status = 200
        self.poster = FakePoster()

    async def _http_get(self, path: str):
        if path == "/backups":
            return self.get_status, self.get_body
        if path == "/addons":
            return 200, {"data": {"addons": []}}
        if path == "/core/api/services":
            return 200, []
        return 404, {"message": "not found"}

    def _mgr(self, token: str = "tok", poster=None) -> SettingsManager:
        return SettingsManager(
            options_path=self.options,
            config_path=self.root / "opencode.json",
            model_restrictions_path=self.root / "model_restrictions.json",
            supervisor_token=token,
            http_post=poster or self.poster,
            http_get=self._http_get,
            oc_api=FakeOCApi(),
            app_mgr=AppIntegrationManager(
                config_dir=self.root,
                config_path=self.root / "opencode.json",
                supervisor_token=token,
                http_get=self._http_get,
            ),
        )

    async def test_backups_parses_and_sorts_newest_first(self) -> None:
        items = await self._mgr().backups()
        self.assertEqual([b["slug"] for b in items], ["new", "partial", "old"])
        self.assertEqual(
            items[0],
            {
                "slug": "new",
                "name": "New full",
                "date": "2026-12-19T10:00:00",
                "size": 2048,
                "type": "full",
                "protected": True,
            },
        )
        self.assertEqual(items[1]["size"], 0)
        self.assertEqual(items[2]["size"], 1024)

    async def test_backups_defensive_and_empty_token(self) -> None:
        self.assertEqual(await self._mgr(token="").backups(), [])
        for body in ({}, {"data": {}}, {"data": {"backups": None}}, "not a dict", []):
            self.get_body = body
            self.assertEqual(await self._mgr().backups(), [], body)
        self.get_body = SUPERVISOR_BACKUPS
        self.get_status = 500
        self.assertEqual(await self._mgr().backups(), [])

    async def test_snapshot_includes_backups_and_non_admin_strips_it(self) -> None:
        mgr = self._mgr()
        snap = await mgr.snapshot()
        self.assertEqual([b["slug"] for b in snap["backups"]], ["new", "partial", "old"])

        sent: list[dict] = []

        async def send(page: dict) -> None:
            sent.append(page)

        await server._handle_settings_command(mgr, send, "settings_get", {}, is_admin=True)
        self.assertEqual(sent[-1]["type"], "settings_state")
        self.assertIn("backups", sent[-1]["settings"])

        sent.clear()
        await server._handle_settings_command(mgr, send, "settings_get", {}, is_admin=False)
        self.assertNotIn("backups", sent[-1]["settings"])

    async def test_backup_create_posts_and_returns_slug(self) -> None:
        mgr = self._mgr()
        msg = await mgr.run_action("backup_create", {})
        self.assertEqual(msg, "Backup started. Slug: abc123")
        self.assertEqual(self.poster.calls, [("/backups/new/full", {})])

    async def test_backup_create_failure_and_missing_token(self) -> None:
        failing = FakePoster(status=400, body={"message": "backup already running"})
        mgr = self._mgr(poster=failing)
        with self.assertRaisesRegex(SettingsError, "backup already running"):
            await mgr.run_action("backup_create", {})
        no_token = self._mgr(token="")
        with self.assertRaisesRegex(SettingsError, "Home Assistant Supervisor"):
            await no_token.run_action("backup_create", {})


if __name__ == "__main__":
    unittest.main()
