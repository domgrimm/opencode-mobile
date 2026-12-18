"""Tests for truthful error reporting in ha-api and the slash-command router hook."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / "antigravity-mobile"
HA_API_BIN = ADDON / "rootfs" / "usr" / "local" / "bin" / "ha-api"
ROUTER = ADDON / "harness" / "hooks" / "user_prompt_router.sh"


class HaServiceErrorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.cache_file = root / "entity_cache.tsv"

        async def handle_light_toggle(req: web.Request) -> web.Response:
            body = await req.json()
            entity = body.get("entity_id")
            if entity == "light.kitchen":
                return web.json_response([{"entity_id": "light.kitchen", "state": "off", "attributes": {}}])
            return web.json_response(
                {"message": f"Referenced entities {entity} are missing or not currently available"},
                status=400,
            )

        async def handle_light_turn_on(req: web.Request) -> web.Response:
            body = await req.json()
            entity = body.get("entity_id")
            if entity is None:
                return web.json_response([])
            if entity == "light.kitchen":
                return web.json_response([{"entity_id": "light.kitchen", "state": "on", "attributes": {}}])
            if entity == "light.noop":
                return web.json_response([])
            return web.json_response(
                {"message": f"Referenced entities {entity} are missing or not currently available"},
                status=400,
            )

        async def handle_error_log(_req: web.Request) -> web.Response:
            return web.Response(text="2026-01-01 ERROR first error\n2026-01-01 INFO fine\n")

        app = web.Application()
        app.router.add_post("/api/services/light/toggle", handle_light_toggle)
        app.router.add_post("/api/services/light/turn_on", handle_light_turn_on)
        app.router.add_get("/api/error_log", handle_error_log)
        self.srv = TestServer(app)
        await self.srv.start_server()
        self.addAsyncCleanup(self.srv.close)

        self.env = os.environ.copy()
        self.env["SUPERVISOR_TOKEN"] = "tok-test"
        self.env["HA_API_BASE"] = str(self.srv.make_url("")).rstrip("/") + "/api"
        self.env["HA_CACHE_FILE"] = str(self.cache_file)

    async def _run_ha_api(self, *args: str) -> tuple[int, str, str]:
        proc = await asyncio.create_subprocess_exec(
            str(HA_API_BIN),
            *args,
            env=self.env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=10)
        return (
            proc.returncode or 0,
            out_b.decode("utf-8", errors="replace"),
            err_b.decode("utf-8", errors="replace"),
        )

    def test_scripts_have_valid_syntax(self) -> None:
        for script in (HA_API_BIN, ROUTER):
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Syntax error in {script}: {res.stderr}")

    async def test_toggle_reports_changed_state_and_rejects_missing_entity(self) -> None:
        rc, out, err = await self._run_ha_api("toggle", "light.kitchen")
        self.assertEqual(rc, 0, err)
        self.assertIn('"entity_id":"light.kitchen"', out)
        self.assertIn('"state":"off"', out)

        rc, out, err = await self._run_ha_api("toggle", "light.missing")
        self.assertNotEqual(rc, 0)
        combined = out + err
        self.assertNotIn("toggled successfully", combined.lower())
        self.assertIn("rejected", err)
        self.assertIn("light.missing", combined)

    async def test_quick_call_surfaces_no_op_and_errors(self) -> None:
        rc, out, err = await self._run_ha_api("quick-call", "light.turn_on", "light.kitchen")
        self.assertEqual(rc, 0, err)
        self.assertIn('"state":"on"', out)

        rc, out, err = await self._run_ha_api("quick-call", "light.turn_on", "light.noop")
        self.assertEqual(rc, 0, err)
        self.assertIn("no entity state changed", out)

        rc, out, err = await self._run_ha_api("quick-call", "light.turn_on", "light.missing")
        self.assertNotEqual(rc, 0)
        self.assertIn("light.missing", out + err)

    async def test_call_uses_service_result(self) -> None:
        rc, out, err = await self._run_ha_api("call", "light.turn_on", '{"entity_id":"light.kitchen"}')
        self.assertEqual(rc, 0, err)
        self.assertIn('"state":"on"', out)

        rc, out, err = await self._run_ha_api("call", "light.turn_on", '{"entity_id":"light.missing"}')
        self.assertNotEqual(rc, 0)
        self.assertIn("light.missing", out + err)

        # No JSON argument sends an empty payload object
        rc, out, err = await self._run_ha_api("call", "light.turn_on")
        self.assertEqual(rc, 0, err)
        self.assertIn("no entity state changed", out)

    async def test_logs_with_no_matching_level_still_succeeds(self) -> None:
        rc, out, err = await self._run_ha_api("logs", "--level", "zzz-no-match")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "")

    def _write_router_inputs(self, prompt: str, fake_ha_api_body: str) -> tuple[dict[str, str], Path]:
        root = Path(self.tmp.name)
        transcript = root / "transcript.jsonl"
        transcript.write_text(
            json.dumps({"type": "USER_INPUT", "content": f"<USER_REQUEST>{prompt}</USER_REQUEST>"}) + "\n",
            encoding="utf-8",
        )
        bin_dir = root / "bin"
        bin_dir.mkdir(exist_ok=True)
        fake = bin_dir / "ha-api"
        fake.write_text("#!/usr/bin/env bash\n" + fake_ha_api_body, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        env = {
            **self.env,
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
        }
        return env, transcript

    def _run_router(self, env: dict[str, str], transcript: Path) -> str:
        res = subprocess.run(
            ["bash", str(ROUTER)],
            input=json.dumps({"transcriptPath": str(transcript)}),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        return payload["injectSteps"][0]["systemMessage"]["systemMessage"]

    def test_router_reports_failure_instead_of_false_success(self) -> None:
        env, transcript = self._write_router_inputs(
            "/toggle light.missing",
            'echo "Error: Home Assistant rejected light.toggle: entity missing" >&2\nexit 1\n',
        )
        msg = self._run_router(env, transcript)
        self.assertIn("Router Failed", msg)
        self.assertIn("light.missing", msg)
        self.assertNotIn("toggled successfully", msg.lower())

    def test_router_reports_success_when_command_succeeds(self) -> None:
        env, transcript = self._write_router_inputs(
            "/toggle light.kitchen",
            'echo \'{"entity_id":"light.kitchen","state":"off"}\'\nexit 0\n',
        )
        msg = self._run_router(env, transcript)
        self.assertIn("Router Executed", msg)
        self.assertIn('"state":"off"', msg)

    def test_router_reports_missing_ha_api_as_failure(self) -> None:
        env, transcript = self._write_router_inputs("turn off switch.fan", "exit 0\n")
        # Remove fake bin from PATH so `command -v ha-api` fails
        env["PATH"] = "/usr/bin:/bin"
        msg = self._run_router(env, transcript)
        self.assertIn("Router Failed", msg)
        self.assertIn("ha-api command not found", msg)


if __name__ == "__main__":
    unittest.main()
