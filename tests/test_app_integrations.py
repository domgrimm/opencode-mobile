"""Tests for per-app Supervisor integrations, auto-MCP wiring, and ha-api app gating."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "opencode-mobile" / "app"
HA_API_BIN = ROOT / "opencode-mobile" / "rootfs" / "usr" / "local" / "bin" / "ha-api"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(str(_FALLBACK))

from app_integrations import AppIntegrationManager  # noqa: E402
from settings_manager import SettingsError, SettingsManager  # noqa: E402


class FakeRunner:
    async def __call__(self, _args: list[str], _timeout: float) -> tuple[int, str, str]:
        return (0, "", "")


class FakePoster:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict | None]] = []

    async def __call__(self, path: str, payload: dict | None):
        self.calls.append((path, payload))
        return (200, {"result": "ok"})


class AppIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.cfg_dir = self.home / ".config" / "opencode"
        self.cfg_dir.mkdir(parents=True)
        self.cfg_path = self.cfg_dir / "opencode.json"
        self.options = Path(self.tmp.name) / "options.json"
        self.options.write_text(json.dumps({"allowed_apps": []}), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_mgr(
        self,
        *,
        addons: list[dict] | None = None,
        info_by_slug: dict[str, dict] | None = None,
        logs_by_slug: dict[str, str] | None = None,
        probe_codes: dict[str, int] | None = None,
        token: str = "tok-sup",
    ) -> SettingsManager:
        addons_list = addons if addons is not None else [
            {
                "slug": "d65d2401_opencode_mobile",
                "name": "OpenCode Mobile",
                "state": "started",
                "version": "1.6.0-beta.5",
            },
            {
                "slug": "5c53de3b_esphome",
                "name": "ESPHome Device Builder",
                "description": "Manage ESPHome devices",
                "state": "started",
                "version": "2026.10.0",
            },
            {
                "slug": "core_mosquitto",
                "name": "Mosquitto broker",
                "description": "MQTT broker",
                "state": "started",
                "version": "6.4.1",
            },
        ]
        info_map = info_by_slug if info_by_slug is not None else {
            "5c53de3b_esphome": {
                "slug": "5c53de3b_esphome",
                "hostname": "5c53de3b-esphome",
                "ingress_port": 6052,
                "state": "started",
            },
            "core_mosquitto": {
                "slug": "core_mosquitto",
                "hostname": "core-mosquitto",
                "state": "started",
            },
        }
        probes = probe_codes if probe_codes is not None else {
            "http://5c53de3b-esphome:6052/api/mcp": 200,
        }

        logs_map = logs_by_slug or {}

        async def http_get(path: str) -> tuple[int, dict | str]:
            if path == "/addons":
                return (200, {"data": {"addons": addons_list}})
            if path.startswith("/addons/") and path.endswith("/info"):
                slug = path[len("/addons/") : -len("/info")]
                if slug in info_map:
                    return (200, {"data": info_map[slug]})
                return (404, {"message": "Not found"})
            if path.startswith("/addons/") and path.endswith("/logs"):
                slug = path[len("/addons/") : -len("/logs")]
                if slug in logs_map:
                    return (200, logs_map[slug])
                return (404, "Not found")
            return (404, {"message": "Not found"})

        async def mcp_probe(url: str) -> int:
            return probes.get(url, 0)

        app_mgr = AppIntegrationManager(
            config_dir=self.cfg_dir,
            config_path=self.cfg_path,
            supervisor_token=token,
            http_get=http_get,
            mcp_probe=mcp_probe,
        )
        return SettingsManager(
            options_path=self.options,
            config_path=self.cfg_path,
            model_restrictions_path=Path(self.tmp.name) / "model_restrictions.json",
            supervisor_token=token,
            http_post=FakePoster(),
            app_mgr=app_mgr,
        )

    async def test_list_apps_default_off_and_filters_self(self) -> None:
        mgr = self._make_mgr()
        apps = await mgr.apps()
        self.assertEqual([a["slug"] for a in apps], ["5c53de3b_esphome", "core_mosquitto"])
        self.assertTrue(all(a["enabled"] is False for a in apps))
        self.assertEqual(apps[0]["mcp"]["name"], "esphome")
        self.assertFalse(apps[0]["mcp"]["wired"])
        self.assertIsNone(apps[1]["mcp"])

    async def test_toggle_esphome_on_and_off_wires_and_removes_mcp(self) -> None:
        mcp_path = self.cfg_path
        mcp_path.write_text(
            json.dumps(
                {
                    "mcp": {
                        "servers": {
                            "home-assistant": {"type": "remote", "url": "http://supervisor/core/api/mcp"}
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        mgr = self._make_mgr()

        msg_on = await mgr.run_action("app_toggle", {"slug": "5c53de3b_esphome", "enabled": True})
        self.assertIn("Enabled 5c53de3b_esphome", msg_on)
        self.assertIn("Restart OpenCode", msg_on)
        self.assertEqual(mgr.allowed_apps(), ["5c53de3b_esphome"])

        saved_mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertEqual(
            saved_mcp["mcp"]["servers"]["esphome"],
            {"type": "remote", "url": "http://5c53de3b-esphome:6052/api/mcp"},
        )
        self.assertIn("home-assistant", saved_mcp["mcp"]["servers"])
        self.assertEqual(stat.S_IMODE(mcp_path.stat().st_mode), 0o600)

        apps = await mgr.apps()
        self.assertTrue(apps[0]["enabled"])
        self.assertTrue(apps[0]["mcp"]["wired"])

        msg_off = await mgr.run_action("app_toggle", {"slug": "5c53de3b_esphome", "enabled": False})
        self.assertIn("Disabled 5c53de3b_esphome", msg_off)
        self.assertIn("Restart OpenCode", msg_off)
        self.assertEqual(mgr.allowed_apps(), [])

        saved_after = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertNotIn("esphome", saved_after["mcp"]["servers"])
        self.assertIn("home-assistant", saved_after["mcp"]["servers"])

    async def test_esphome_auth_required_and_external_url_preserved(self) -> None:
        mcp_path = self.cfg_path
        external_entry = {"type": "remote", "url": "https://esphome.example.com/api/mcp"}
        mcp_path.write_text(json.dumps({"mcp": {"servers": {"esphome": external_entry}}}), encoding="utf-8")

        mgr = self._make_mgr(probe_codes={"http://5c53de3b-esphome:6052/api/mcp": 401})
        msg = await mgr.run_action("app_toggle", {"slug": "5c53de3b_esphome", "enabled": True})
        self.assertIn("auth required", msg)
        self.assertNotIn("Restart OpenCode", msg)

        # Turning off does not clobber an external user-managed ESPHome server URL
        await mgr.run_action("app_toggle", {"slug": "5c53de3b_esphome", "enabled": False})
        saved = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["mcp"]["servers"]["esphome"], external_entry)

    async def test_sync_all_allowed_removes_stale_internal_mcp_entry(self) -> None:
        mcp_path = self.cfg_path
        mcp_path.write_text(
            json.dumps(
                {
                    "mcp": {
                        "servers": {
                            "esphome": {"type": "remote", "url": "http://5c53de3b-esphome:6052/api/mcp"},
                            "home-assistant": {"type": "remote", "url": "http://supervisor/core/api/mcp"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        mgr = self._make_mgr()
        await mgr.app_mgr.sync_all_allowed([])
        saved = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertNotIn("esphome", saved["mcp"]["servers"])
        self.assertIn("home-assistant", saved["mcp"]["servers"])

    async def test_rejects_invalid_and_self_slugs(self) -> None:
        mgr = self._make_mgr()
        for bad in ("self", "opencode_mobile", "d65d2401_opencode_mobile", "../etc", "bad slug"):
            with self.subTest(slug=bad):
                with self.assertRaises(SettingsError):
                    await mgr.run_action("app_toggle", {"slug": bad, "enabled": True})
        with self.assertRaises(SettingsError):
            await mgr.run_action("app_sync_mcp", {"slug": "5c53de3b_esphome"})

    async def test_generic_app_probes_ports_and_cleans_up_on_disable(self) -> None:
        addons = [
            {
                "slug": "abcd1234_smart_app",
                "name": "Smart App",
                "state": "started",
                "version": "1.2.0",
            }
        ]
        info_map = {
            "abcd1234_smart_app": {
                "slug": "abcd1234_smart_app",
                "hostname": "abcd1234-smart-app",
                "ingress_port": 8099,
                "network": {"8125/tcp": None},
                "state": "started",
            }
        }
        probes = {
            "http://abcd1234-smart-app:8099/api/mcp": 404,
            "http://abcd1234-smart-app:8099/mcp": 415,
            "http://abcd1234-smart-app:8125/api/mcp": 404,
            "http://abcd1234-smart-app:8125/mcp": 200,
        }
        mgr = self._make_mgr(addons=addons, info_by_slug=info_map, probe_codes=probes)
        msg_on = await mgr.run_action("app_toggle", {"slug": "abcd1234_smart_app", "enabled": True})
        self.assertIn("Wired abcd1234_smart_app MCP", msg_on)
        self.assertIn("Restart OpenCode", msg_on)

        mcp_path = self.cfg_path
        saved = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertEqual(
            saved["mcp"]["servers"]["abcd1234_smart_app"],
            {"type": "remote", "url": "http://abcd1234-smart-app:8125/mcp"},
        )

        apps = await mgr.apps()
        self.assertTrue(apps[0]["mcp"]["wired"])
        self.assertTrue(apps[0]["mcp"]["generic"])

        msg_off = await mgr.run_action("app_toggle", {"slug": "abcd1234_smart_app", "enabled": False})
        self.assertIn("Removed abcd1234_smart_app MCP server", msg_off)
        saved_after = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertNotIn("abcd1234_smart_app", saved_after["mcp"]["servers"])

    async def test_ha_mcp_discovers_secret_path_from_logs_and_masks_secret(self) -> None:
        secret_tok = "private_zctpwlX7ZkIAr7oqdfLPxw"
        addons = [
            {
                "slug": "ab12cd34_ha_mcp",
                "name": "Home Assistant MCP Server",
                "state": "started",
                "version": "2.0.0",
            }
        ]
        info_map = {
            "ab12cd34_ha_mcp": {
                "slug": "ab12cd34_ha_mcp",
                "hostname": "ab12cd34-ha-mcp",
                "network": {"9583/tcp": 9583},
                "state": "started",
            }
        }
        logs_map = {
            "ab12cd34_ha_mcp": (
                "\x1b[32mINFO\x1b[0m Listening on http://0.0.0.0:9583/private_oldtoken123456\n"
                f"\x1b[32mINFO\x1b[0m MCP URL: http://homeassistant.local:9583/{secret_tok}\n"
            )
        }
        probes = {f"http://ab12cd34-ha-mcp:9583/{secret_tok}": 200}

        mgr = self._make_mgr(addons=addons, info_by_slug=info_map, logs_by_slug=logs_map, probe_codes=probes)
        msg_on = await mgr.run_action("app_toggle", {"slug": "ab12cd34_ha_mcp", "enabled": True})
        self.assertIn("Wired ha-mcp MCP", msg_on)
        self.assertNotIn(secret_tok, msg_on)
        self.assertIn("Restart OpenCode", msg_on)

        mcp_path = self.cfg_path
        saved = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertEqual(
            saved["mcp"]["servers"]["ha-mcp"],
            {"type": "remote", "url": f"http://ab12cd34-ha-mcp:9583/{secret_tok}"},
        )

        apps = await mgr.apps()
        self.assertTrue(apps[0]["mcp"]["wired"])
        self.assertNotIn(secret_tok, apps[0]["mcp"]["url"])

        await mgr.app_mgr.sync_all_allowed([])
        saved_after = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertNotIn("ha-mcp", saved_after["mcp"]["servers"])

    async def test_default_mcp_probe_rejects_spa_html_and_accepts_jsonrpc(self) -> None:
        async def handle_html(_req: web.Request) -> web.Response:
            return web.Response(text="<html><body>SPA</body></html>", content_type="text/html")

        async def handle_rpc_error(_req: web.Request) -> web.Response:
            return web.json_response({"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Method not found"}})

        async def handle_mcp(_req: web.Request) -> web.Response:
            return web.json_response({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}})

        async def handle_sse(_req: web.Request) -> web.Response:
            body = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"test"}}}\n\n'
            return web.Response(text=body, content_type="text/event-stream")

        app = web.Application()
        app.router.add_post("/api/mcp", handle_html)
        app.router.add_post("/rpc_err", handle_rpc_error)
        app.router.add_post("/mcp", handle_mcp)
        app.router.add_post("/sse_mcp", handle_sse)
        srv = TestServer(app)
        await srv.start_server()
        self.addAsyncCleanup(srv.close)

        mgr = AppIntegrationManager(config_dir=self.cfg_dir)
        self.assertEqual(await mgr._default_mcp_probe(str(srv.make_url("/api/mcp"))), 415)
        self.assertEqual(await mgr._default_mcp_probe(str(srv.make_url("/rpc_err"))), 415)
        self.assertEqual(await mgr._default_mcp_probe(str(srv.make_url("/mcp"))), 200)
        self.assertEqual(await mgr._default_mcp_probe(str(srv.make_url("/sse_mcp"))), 200)

    async def test_hostname_validation_and_bounded_log_tail_and_manual_preservation(self) -> None:
        # 1. Invalid / unsafe hostnames are never probed
        for bad_host in ("evil.com", "localhost", "supervisor", "bad:8080", "a/b"):
            urls = AppIntegrationManager._candidate_urls(
                "my_app",
                {"hostname": bad_host, "ingress_port": 8080},
                None,
            )
            self.assertEqual(urls, [], f"Expected empty candidate URLs for {bad_host}")

        # 2. Large logs are bounded to trailing 512 KB and still find /private_... at the tail
        big_prefix = ("x" * 1024 + "\n") * 650  # ~650 KB > 512 KB
        tail_secret = "/private_recentSecret987654321"

        async def handle_big_logs(_req: web.Request) -> web.Response:
            return web.Response(text=big_prefix + f"INFO ready http://0.0.0.0:9583{tail_secret}\n")

        log_app = web.Application()
        log_app.router.add_get("/addons/ab12cd34_ha_mcp/logs", handle_big_logs)
        log_srv = TestServer(log_app)
        await log_srv.start_server()
        self.addAsyncCleanup(log_srv.close)

        mgr = AppIntegrationManager(
            config_dir=self.cfg_dir,
            supervisor_url=str(log_srv.make_url("")).rstrip("/"),
            supervisor_token="tok-sup",
        )
        logs = await mgr.get_app_logs("ab12cd34_ha_mcp")
        self.assertLessEqual(len(logs.encode("utf-8")), 512 * 1024)
        self.assertIn(tail_secret, logs)

        # 3. sync_all_allowed preserves manually configured internal MCP entries
        mcp_path = self.cfg_path
        # First sync creates managed_app_mcp.json
        await mgr.sync_all_allowed([])
        custom_with_headers = {
            "type": "remote",
            "url": "http://custom-app:7000/api/mcp",
            "headers": {"Authorization": "Bearer secret"},
        }
        manual_plain = {
            "type": "remote",
            "url": "http://manual-addon:6052/api/mcp",
        }
        mcp_path.write_text(
            json.dumps(
                {
                    "mcp": {
                        "servers": {
                            "custom-hdr": custom_with_headers,
                            "manual-plain": manual_plain,
                            "home-assistant": {"type": "remote", "url": "http://supervisor/core/api/mcp"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        await mgr.sync_all_allowed([])
        saved = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["mcp"]["servers"]["custom-hdr"], custom_with_headers)
        self.assertEqual(saved["mcp"]["servers"]["manual-plain"], manual_plain)


class HaApiAppGatingTests(unittest.IsolatedAsyncioTestCase):
    async def test_ha_api_app_enforces_allowed_apps(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        options_path = Path(tmp.name) / "options.json"
        options_path.write_text(json.dumps({"allowed_apps": []}), encoding="utf-8")

        actions_called: list[str] = []

        async def handle_addons(_req: web.Request) -> web.Response:
            return web.json_response(
                {
                    "data": {
                        "addons": [
                            {"slug": "5c53de3b_esphome", "name": "ESPHome", "state": "started", "version": "2026.10.0"},
                            {"slug": "core_mosquitto", "name": "Mosquitto", "state": "started", "version": "6.4.1"},
                        ]
                    }
                }
            )

        async def handle_info(req: web.Request) -> web.Response:
            slug = req.match_info["slug"]
            return web.json_response(
                {
                    "data": {
                        "slug": slug,
                        "name": "ESPHome",
                        "state": "started",
                        "options": {"secret_password": "topsecret-value", "mode": "safe"},
                    }
                }
            )

        async def handle_logs(_req: web.Request) -> web.Response:
            lines = [f"logline-{i}" for i in range(1, 250)]
            lines.append("Authorization: Bearer super_secret_token_12345")
            lines.append("Listening on http://0.0.0.0:9583/private_verySecretToken999?token=abcxyz")
            return web.Response(text="\n".join(lines) + "\n")

        async def handle_action(req: web.Request) -> web.Response:
            actions_called.append(f"{req.match_info['slug']}:{req.match_info['act']}")
            return web.json_response({"result": "ok"})

        app = web.Application()
        app.router.add_get("/addons", handle_addons)
        app.router.add_get("/addons/{slug}/info", handle_info)
        app.router.add_get("/addons/{slug}/logs", handle_logs)
        app.router.add_post("/addons/{slug}/{act}", handle_action)
        srv = TestServer(app)
        await srv.start_server()
        self.addAsyncCleanup(srv.close)

        env = os.environ.copy()
        env["SUPERVISOR_TOKEN"] = "tok-test"
        env["HA_SUP_BASE"] = str(srv.make_url("")).rstrip("/")
        env["HA_OPTIONS_PATH"] = str(options_path)

        async def run_ha_api(*args: str) -> tuple[int, str, str]:
            proc = await asyncio.create_subprocess_exec(
                str(HA_API_BIN),
                *args,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=10)
            return (
                proc.returncode or 0,
                out_b.decode("utf-8", errors="replace"),
                err_b.decode("utf-8", errors="replace"),
            )

        # Default empty allowlist blocks app info/logs/control
        rc, out, _ = await run_ha_api("app", "list")
        self.assertEqual(rc, 0)
        self.assertIn("No connected apps enabled", out)

        rc, _, err = await run_ha_api("app", "info", "5c53de3b_esphome")
        self.assertNotEqual(rc, 0)
        self.assertIn("not enabled in allowed_apps", err)

        # Allow 5c53de3b_esphome only
        options_path.write_text(json.dumps({"allowed_apps": ["5c53de3b_esphome"]}), encoding="utf-8")

        rc, out, _ = await run_ha_api("app", "list")
        self.assertEqual(rc, 0)
        self.assertIn("5c53de3b_esphome", out)
        self.assertNotIn("core_mosquitto", out)

        rc, out, _ = await run_ha_api("app", "info", "5c53de3b_esphome")
        self.assertEqual(rc, 0)
        info_json = json.loads(out)
        self.assertEqual(info_json["slug"], "5c53de3b_esphome")
        self.assertNotIn("options", info_json)
        self.assertNotIn("topsecret-value", out)
        self.assertEqual(sorted(info_json["option_keys"]), ["mode", "secret_password"])

        rc, out, _ = await run_ha_api("app", "logs", "5c53de3b_esphome", "--tail", "500")
        self.assertEqual(rc, 0)
        log_lines = out.strip().splitlines()
        self.assertEqual(len(log_lines), 200)
        self.assertNotIn("super_secret_token_12345", out)
        self.assertNotIn("private_verySecretToken999", out)
        self.assertNotIn("abcxyz", out)
        self.assertIn("Bearer [REDACTED]", out)
        self.assertIn("/private_[REDACTED]", out)

        rc, _, _ = await run_ha_api("app", "restart", "5c53de3b_esphome")
        self.assertEqual(rc, 0)
        self.assertEqual(actions_called, ["5c53de3b_esphome:restart"])

        # Other un-enabled apps remain blocked
        rc, _, _ = await run_ha_api("app", "restart", "core_mosquitto")
        self.assertNotEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
