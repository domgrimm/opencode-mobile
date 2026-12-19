"""Tests for zero-token Home Assistant diagnostics actions."""

from __future__ import annotations

import asyncio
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
    sys.path.append(str(_FALLBACK))

from settings_manager import SettingsError, SettingsManager  # noqa: E402


class FakeProc:
    def __init__(self, out: str = "", err: str = "", code: int = 0, timeout: bool = False) -> None:
        self.out = out
        self.err = err
        self.returncode = code
        self.timeout = timeout
        self.killed = False

    async def communicate(self):
        if self.timeout:
            raise asyncio.TimeoutError
        return self.out.encode(), self.err.encode()

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        self.returncode = -9
        return self.returncode


class HaDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.options = self.root / "options.json"
        self.options.write_text("{}", encoding="utf-8")

    def make(self, token: str = "tok-sup") -> SettingsManager:
        return SettingsManager(
            options_path=self.options,
            config_path=self.root / "opencode.json",
            model_restrictions_path=self.root / "model_restrictions.json",
            supervisor_token=token,
        )

    def fake_cli(self, proc: FakeProc):
        return mock.patch("asyncio.create_subprocess_exec", new=mock.AsyncMock(return_value=proc))

    async def test_check_valid_invalid_and_failed(self) -> None:
        valid = FakeProc(out='{\n  "result": "valid",\n  "errors": null\n}\n')
        with self.fake_cli(valid) as spawn:
            msg = await self.make().run_action("ha_check")
        self.assertEqual(msg, "Configuration is valid.")
        self.assertEqual(spawn.await_args.args, ("ha-api", "check"))
        self.assertEqual(
            spawn.await_args.kwargs,
            {"stdout": asyncio.subprocess.PIPE, "stderr": asyncio.subprocess.PIPE},
        )

        bad = FakeProc(out='{"result": "invalid", "errors": {"automation": "bad trigger"}}')
        with self.fake_cli(bad):
            msg = await self.make().run_action("ha_check")
        self.assertIn("bad trigger", msg)
        self.assertIn('"result": "invalid"', msg)

        failed = FakeProc(err="Error: Home Assistant rejected check\n", code=1)
        with self.fake_cli(failed), self.assertRaises(SettingsError) as ctx:
            await self.make().run_action("ha_check")
        self.assertIn("rejected check", str(ctx.exception))

    async def test_log_tail_and_empty(self) -> None:
        log = "2026-12-19 10:00:00 ERROR first\n2026-12-19 10:00:01 ERROR second"
        with self.fake_cli(FakeProc(out=log + "\n")) as spawn:
            msg = await self.make().run_action("ha_log")
        self.assertEqual(msg, log)
        self.assertEqual(spawn.await_args.args, ("ha-api", "logs", "--tail", "30"))

        with self.fake_cli(FakeProc(out="\n\n")):
            self.assertEqual(await self.make().run_action("ha_log"), "No recent error-log lines.")

    async def test_unavailable_filters_tsv_and_spaced_output(self) -> None:
        tsv = "\n".join(
            [
                "light.kitchen\ton\tKitchen Light",
                "sensor.door\tunavailable\tFront Door",
                "sensor.temp\tunknown\tTemperature",
                "sun.sun\tbelow_horizon\tSun",
                "malformed line without tabs",
            ]
        )
        with self.fake_cli(FakeProc(out=tsv + "\n")) as spawn:
            msg = await self.make().run_action("ha_unavailable")
        self.assertEqual(msg, "sensor.door\tunavailable\tFront Door\nsensor.temp\tunknown\tTemperature")
        self.assertEqual(spawn.await_args.args, ("ha-api", "states"))

        spaced = "light.kitchen       on           Kitchen Light\nsensor.door         unavailable  Front Door\n"
        with self.fake_cli(FakeProc(out=spaced)):
            msg = await self.make().run_action("ha_unavailable")
        self.assertEqual(msg, "sensor.door         unavailable  Front Door")

        with self.fake_cli(FakeProc(out="light.kitchen\ton\tKitchen Light\n")):
            self.assertEqual(
                await self.make().run_action("ha_unavailable"),
                "No unavailable or unknown entities.",
            )

    async def test_fixed_argv_ignores_user_args(self) -> None:
        weird = {"command": "rm -rf /", "entity": "light.x; reboot", "tail": "9999"}
        with self.fake_cli(FakeProc(out='{"result": "valid"}')) as spawn:
            await self.make().run_action("ha_check", weird)
            await self.make().run_action("ha_log", weird)
            await self.make().run_action("ha_unavailable", weird)
        self.assertEqual(
            [c.args for c in spawn.await_args_list],
            [
                ("ha-api", "check"),
                ("ha-api", "logs", "--tail", "30"),
                ("ha-api", "states"),
            ],
        )

    async def test_output_truncated_at_8kb(self) -> None:
        with self.fake_cli(FakeProc(out="x" * 9000)):
            msg = await self.make().run_action("ha_log")
        self.assertTrue(msg.endswith("…"))
        self.assertLess(len(msg), 9000)
        self.assertLessEqual(len(msg), 8192 + 2)
        self.assertTrue(msg.startswith("x" * 100))

    async def test_timeout_kills_process(self) -> None:
        proc = FakeProc(timeout=True)
        with self.fake_cli(proc), self.assertRaises(SettingsError) as ctx:
            await self.make().run_action("ha_log")
        self.assertTrue(proc.killed)
        self.assertIn("timed out", str(ctx.exception))

    async def test_requires_supervisor_token(self) -> None:
        mgr = self.make(token="")
        for action in ("ha_check", "ha_log", "ha_unavailable"):
            with self.subTest(action=action):
                with self.fake_cli(FakeProc()) as spawn:
                    with self.assertRaises(SettingsError) as ctx:
                        await mgr.run_action(action)
                self.assertIn("homeassistant_api", str(ctx.exception))
                spawn.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
