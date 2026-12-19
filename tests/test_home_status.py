"""Tests for the admin-only read-only Home status panel."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APP_DIR = Path(__file__).resolve().parents[1] / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(_FALLBACK)

import server  # noqa: E402
from app_integrations import AppIntegrationManager  # noqa: E402
from settings_manager import SettingsManager  # noqa: E402


class FakeOCApi:
    async def __call__(self, method: str, path: str, body):
        if path == "/api/info":
            return 200, {"version": "2.6.4", "pid": 1, "urls": [], "paths": {"tmp": "/tmp"}}
        if path in ("/api/mcp", "/api/plugin", "/api/skill", "/api/command", "/api/session?limit=500", "/api/session/active"):
            return 200, []
        if path.startswith("/api/experimental/"):
            return 200, {}
        return 200, {}


class HomeStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.options = self.root / "options.json"
        self.options.write_text("{}", encoding="utf-8")
        self.states = []
        self.states_status = 200
        self.states_error = None
        self.logs = ""
        self.logs_error = None

    async def _http_get(self, path: str):
        if path == "/core/api/states":
            if self.states_error is not None:
                raise self.states_error
            return self.states_status, self.states
        if path == "/backups":
            return 200, {"data": {"backups": []}}
        if path == "/addons":
            return 200, {"data": {"addons": []}}
        if path == "/core/api/services":
            return 200, []
        return 404, {"message": "not found"}

    async def _fake_cli(self, args: list[str], timeout: float = 60.0) -> str:
        if self.logs_error is not None:
            raise self.logs_error
        return self.logs

    def _mgr(self, token: str = "tok") -> SettingsManager:
        mgr = SettingsManager(
            options_path=self.options,
            config_path=self.root / "opencode.json",
            model_restrictions_path=self.root / "model_restrictions.json",
            supervisor_token=token,
            http_get=self._http_get,
            oc_api=FakeOCApi(),
            app_mgr=AppIntegrationManager(
                config_dir=self.root,
                config_path=self.root / "opencode.json",
                supervisor_token=token,
                http_get=self._http_get,
            ),
        )
        mgr._ha_cli = self._fake_cli
        return mgr

    async def test_unavailable_filter_sort_and_cap(self) -> None:
        self.states = [
            {"entity_id": "sensor.z", "state": "unavailable", "attributes": {"friendly_name": "Zed"}},
            {"entity_id": "sensor.a", "state": "unknown", "attributes": {}},
            {"entity_id": "light.ok", "state": "on", "attributes": {}},
            "not a dict",
        ] + [
            {"entity_id": f"sensor.u{i:03d}", "state": "unavailable", "attributes": {}} for i in range(60)
        ]
        out = await self._mgr().home_status()
        self.assertTrue(out["available"])
        self.assertEqual(out["unavailableCount"], 62)
        self.assertEqual(len(out["unavailable"]), 50)
        ids = [e["entity_id"] for e in out["unavailable"]]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(out["unavailable"][0], {"entity_id": "sensor.a", "state": "unknown", "name": "sensor.a"})

        self.states = [{"entity_id": "sensor.z", "state": "unavailable", "attributes": {"friendly_name": "Zed"}}]
        out = await self._mgr().home_status()
        self.assertEqual(out["unavailable"], [{"entity_id": "sensor.z", "state": "unavailable", "name": "Zed"}])

    async def test_low_battery_detection_threshold_sort_and_cap(self) -> None:
        self.states = [
            {"entity_id": "sensor.blevel", "state": "on", "attributes": {"battery_level": 12, "friendly_name": "Door"}},
            {"entity_id": "sensor.battr", "state": "on", "attributes": {"battery": 9}},
            {"entity_id": "sensor.bool", "state": "on", "attributes": {"battery": True}},
            {"entity_id": "sensor.at20", "state": "on", "attributes": {"battery_level": 20}},
            {"entity_id": "sensor.unavail", "state": "unavailable", "attributes": {"battery_level": 5}},
            {"entity_id": "sensor.text", "state": "on", "attributes": {"battery_level": "5"}},
        ] + [
            {"entity_id": f"sensor.b{i:03d}", "state": "on", "attributes": {"battery": 15}} for i in range(60)
        ]
        out = await self._mgr().home_status()
        self.assertEqual(out["lowBatteryCount"], 62)
        self.assertEqual(len(out["lowBattery"]), 50)
        levels = [e["level"] for e in out["lowBattery"]]
        self.assertEqual(levels, sorted(levels))
        self.assertEqual(out["lowBattery"][0], {"entity_id": "sensor.battr", "name": "sensor.battr", "level": 9})
        self.assertIn({"entity_id": "sensor.blevel", "name": "Door", "level": 12}, out["lowBattery"])

    async def test_unavailable_without_token(self) -> None:
        mgr = self._mgr(token="")
        with mock.patch.object(mgr, "_http_get", side_effect=AssertionError("no call")):
            out = await mgr.home_status()
        self.assertEqual(out, {"available": False})

    async def test_states_fetch_failures_do_not_raise(self) -> None:
        mgr = self._mgr()
        for setup in ("status", "non-list", "exception"):
            with self.subTest(setup=setup):
                self.states_status = 200
                self.states = []
                self.states_error = None
                if setup == "status":
                    self.states_status = 500
                    self.states = {"message": "boom"}
                elif setup == "non-list":
                    self.states = {"message": "not a list"}
                else:
                    self.states_error = RuntimeError("network down")
                out = await mgr.home_status()
                self.assertFalse(out["available"])
                self.assertEqual(out["unavailable"], [])
                self.assertEqual(out["lowBattery"], [])

    async def test_error_count_and_cli_failure(self) -> None:
        self.logs = "ERROR first\ninfo line\n  second error here \n\nERROR-again\n"
        out = await self._mgr().home_status()
        self.assertEqual(out["errorCount"], 3)
        self.assertEqual(out["errors"], self.logs)

        self.logs_error = RuntimeError("ha-api failed")
        out = await self._mgr().home_status()
        self.assertEqual(out["errorCount"], 0)
        self.assertEqual(out["errors"], "")

    async def test_snapshot_includes_and_non_admin_strips(self) -> None:
        mgr = self._mgr()
        snap = await mgr.snapshot()
        self.assertIn("home_status", snap)
        self.assertTrue(snap["home_status"]["available"])

        sent: list[dict] = []

        async def send(page: dict) -> None:
            sent.append(page)

        await server._handle_settings_command(mgr, send, "settings_get", {}, is_admin=True)
        self.assertIn("home_status", sent[-1]["settings"])

        sent.clear()
        await server._handle_settings_command(mgr, send, "settings_get", {}, is_admin=False)
        self.assertNotIn("home_status", sent[-1]["settings"])


if __name__ == "__main__":
    unittest.main()
