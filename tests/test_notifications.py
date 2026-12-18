"""Tests for optional completion notifications (notifier, ACP hooks, visibility wiring)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(str(_FALLBACK))

import server  # noqa: E402
from oc_client import OCClient  # noqa: E402, F401  (import check: the adapter module must exist)
from notifier import HANotifier, normalize_notify_service, parse_notify_services  # noqa: E402
from settings_manager import SettingsError, SettingsManager  # noqa: E402

FAKE_ACP = r"""
import json, sys

pending = {}

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": 1,
            "agentInfo": {"name": "Fake ACP", "version": "0.1.0"},
            "agentCapabilities": {"loadSession": True},
        }})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "sessionId": "sess-1",
            "modes": {"currentModeId": "default", "availableModes": [{"id": "default", "name": "Default"}]},
        }})
    elif method == "session/prompt":
        sid = params.get("sessionId")
        text = "".join(i.get("text", "") for i in (params.get("prompt") or []) if isinstance(i, dict))
        if text == "ASK_PERM":
            pending["perm_mid"] = mid
            pending["sid"] = sid
            send({"jsonrpc": "2.0", "id": 9001, "method": "session/request_permission", "params": {
                "sessionId": sid,
                "toolCall": {"title": "Run tool", "kind": "edit"},
                "options": [{"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"}],
            }})
        elif text == "ASK_Q":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "sessionId": sid,
                "update": {"sessionUpdate": "tool_call", "toolCallId": "q1", "name": "ask_question",
                           "status": "in_progress", "title": "Ask",
                           "args": {"questions": [{"question": "Which?", "options": ["A", "B"]}]}},
            }})
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        elif text == "FAIL":
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "boom"}})
        else:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done"}},
            }})
            send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
    elif "result" in msg and mid == 9001:
        send({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": pending["sid"],
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Permitted"}},
        }})
        send({"jsonrpc": "2.0", "id": pending["perm_mid"], "result": {"stopReason": "end_turn"}})
"""


class FakeNotifier:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def notify(self, title: str, message: str) -> bool:
        self.calls.append((title, message))
        return True


class FakeRunner:
    async def __call__(self, _args, _timeout):
        return 0, "", ""


class FakePoster:
    def __init__(self, status: int = 200, body: dict | None = None) -> None:
        self.status = status
        self.body = body if body is not None else {"result": "ok"}
        self.calls: list[tuple[str, dict | None]] = []

    async def __call__(self, path: str, payload: dict | None):
        self.calls.append((path, payload))
        return self.status, self.body


class NotifierUnitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.options = Path(self.tmp.name) / "options.json"

    def _write_options(self, data: dict) -> None:
        self.options.write_text(json.dumps(data), encoding="utf-8")

    def test_normalize_notify_service(self) -> None:
        self.assertEqual(normalize_notify_service("notify.mobile_app_pixel"), "mobile_app_pixel")
        self.assertEqual(normalize_notify_service(" Mobile_App_Pixel "), "mobile_app_pixel")
        self.assertEqual(normalize_notify_service(""), "")
        self.assertEqual(normalize_notify_service("notify.bad-name!"), "")
        self.assertEqual(normalize_notify_service("notify."), "")

    def test_parse_notify_services_filters_and_labels_devices(self) -> None:
        parsed = parse_notify_services(
            [
                {"domain": "light", "services": {"turn_on": {}}},
                {
                    "domain": "notify",
                    "services": {
                        "persistent_notification": {"name": "Persistent Notification"},
                        "mobile_app_pixel_8": {
                            "name": "Send a notification to Pixel 8",
                            "description": "Send a notification to Pixel 8",
                        },
                        "mobile_app_kitchen_tablet": {},
                        "notify": {"name": "Notify"},
                    },
                },
            ]
        )
        self.assertEqual(
            [(s["service"], s["name"]) for s in parsed],
            [
                ("notify.mobile_app_kitchen_tablet", "Mobile app · Kitchen Tablet"),
                ("notify.mobile_app_pixel_8", "Mobile app · Pixel 8"),
                ("notify.notify", "All notify services"),
                ("notify.persistent_notification", "Home Assistant notifications"),
            ],
        )

        # Also tolerate a dict mapping domain -> services.
        parsed_dict = parse_notify_services({"notify": {"mobile_app_pixel": {"name": "Pixel"}}})
        self.assertEqual(
            parsed_dict,
            [
                {
                    "slug": "mobile_app_pixel",
                    "service": "notify.mobile_app_pixel",
                    "name": "Mobile app · Pixel",
                    "description": "",
                }
            ],
        )

    async def test_disabled_when_unset_or_missing_token(self) -> None:
        self._write_options({})
        poster = FakePoster()
        notifier = HANotifier(options_path=self.options, supervisor_token="tok", http_post=poster)
        self.assertFalse(await notifier.notify("Antigravity", "Finished: Chat"))
        self.assertEqual(poster.calls, [])

        self._write_options({"notify_service": "notify.mobile_app_pixel"})
        no_token = HANotifier(options_path=self.options, supervisor_token="", http_post=poster)
        self.assertFalse(await no_token.notify("Antigravity", "Finished: Chat"))
        self.assertEqual(poster.calls, [])

    async def test_posts_to_notify_service_and_handles_errors(self) -> None:
        self._write_options({"notify_service": "notify.mobile_app_pixel"})
        poster = FakePoster()
        notifier = HANotifier(options_path=self.options, supervisor_token="tok", http_post=poster)
        self.assertTrue(await notifier.notify("Antigravity", "Finished: Kitchen lights"))
        self.assertEqual(
            poster.calls,
            [
                (
                    "/core/api/services/notify/mobile_app_pixel",
                    {"title": "Antigravity", "message": "Finished: Kitchen lights"},
                )
            ],
        )

        poster.status = 400
        self.assertFalse(await notifier.notify("Antigravity", "Finished: Chat"))

        async def boom(_path, _payload):
            raise RuntimeError("offline")

        failing = HANotifier(options_path=self.options, supervisor_token="tok", http_post=boom)
        self.assertFalse(await failing.notify("Antigravity", "Finished: Chat"))

    async def test_multi_device_custom_title_and_event_preferences(self) -> None:
        self._write_options(
            {
                "notify_services": ["notify.mobile_app_phone", "mobile_app_tablet", "notify.mobile_app_phone"],
                "notify_service": "notify.mobile_app_legacy",
                "notify_title": "Home Bot",
                "notify_on_finish": False,
                "notify_on_failure": True,
                "notify_only_when_away": False,
            }
        )
        poster = FakePoster()
        notifier = HANotifier(options_path=self.options, supervisor_token="tok", http_post=poster)
        self.assertEqual(
            notifier.service_slugs(),
            ["mobile_app_phone", "mobile_app_tablet", "mobile_app_legacy"],
        )
        self.assertEqual(notifier.title(), "Home Bot")
        self.assertFalse(notifier.should_notify("finish", False))
        self.assertTrue(notifier.should_notify("failure", True))
        self.assertTrue(notifier.should_notify("attention", True))
        self.assertTrue(await notifier.notify("Home Bot", "Done: Kitchen"))
        self.assertEqual(
            [call[0] for call in poster.calls],
            [
                "/core/api/services/notify/mobile_app_phone",
                "/core/api/services/notify/mobile_app_tablet",
                "/core/api/services/notify/mobile_app_legacy",
            ],
        )
        self.assertEqual(poster.calls[0][1], {"title": "Home Bot", "message": "Done: Kitchen"})

    async def test_send_test_reports_success_and_failure(self) -> None:
        self._write_options({"notify_services": ["notify.mobile_app_phone", "notify.mobile_app_tablet"]})
        poster = FakePoster()
        notifier = HANotifier(options_path=self.options, supervisor_token="tok", http_post=poster)
        res = await notifier.send_test()
        self.assertTrue(res["ok"])
        self.assertEqual(res["sent"], ["mobile_app_phone", "mobile_app_tablet"])
        self.assertEqual(res["message"], "Test notification sent to 2 devices.")
        self.assertEqual(poster.calls[0][1]["message"], "Test notification from Antigravity Mobile.")

        poster.status = 400
        poster.body = {"message": "Service not found"}
        res = await notifier.send_test()
        self.assertFalse(res["ok"])
        self.assertIn("HTTP 400: Service not found", res["message"])

        self._write_options({})
        res = await HANotifier(options_path=self.options, supervisor_token="tok", http_post=poster).send_test()
        self.assertFalse(res["ok"])
        self.assertIn("Choose at least one", res["message"])

    async def test_settings_normalizes_and_validates_notify_preferences(self) -> None:
        self._write_options({})
        poster = FakePoster()
        mgr = SettingsManager(
            options_path=self.options,
            config_path=Path(self.tmp.name) / "opencode.json",
            model_restrictions_path=Path(self.tmp.name) / "model_restrictions.json",
            supervisor_token="tok",
            http_post=poster,
        )
        res = await mgr.update_addon_options({"notify_service": "mobile_app_pixel"})
        self.assertEqual(res["notify_service"], "notify.mobile_app_pixel")
        self.assertEqual(poster.calls[-1][0], "/addons/self/options")
        self.assertEqual(poster.calls[-1][1]["options"]["notify_service"], "notify.mobile_app_pixel")

        res = await mgr.update_addon_options(
            {
                "notify_services": ["notify.mobile_app_a", "mobile_app_b", "notify.mobile_app_a"],
                "notify_service": "",
                "notify_on_finish": False,
                "notify_on_failure": False,
                "notify_on_attention": False,
                "notify_only_when_away": False,
                "notify_title": " Home Bot ",
            }
        )
        self.assertEqual(res["notify_services"], ["notify.mobile_app_a", "notify.mobile_app_b"])
        self.assertEqual(res["notify_service"], "")
        self.assertFalse(res["notify_on_finish"])
        self.assertFalse(res["notify_only_when_away"])
        self.assertEqual(res["notify_title"], "Home Bot")

        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"notify_service": "notify.bad-name!"})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"notify_services": ["notify.bad-name!"]})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"notify_title": "x" * 101})
        with self.assertRaises(SettingsError):
            await mgr.update_addon_options({"notify_on_finish": "yes"})

        poster.calls.clear()
        mgr.notifier = HANotifier(options_path=self.options, supervisor_token="tok", http_post=poster)
        message = await mgr.run_action("notify_test")
        self.assertEqual(message, "Test notification sent to 2 devices.")
        self.assertEqual(poster.calls[-1][0], "/core/api/services/notify/mobile_app_b")

        res = await mgr.update_addon_options({"notify_service": ""})
        self.assertEqual(res["notify_service"], "")


class FakeNotifier:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def notify(self, title: str, message: str) -> bool:
        self.calls.append((title, message))
        return True


class FakeOCClient:
    """Minimal adapter stand-in exposing the view-checker contract used by server.py."""

    def __init__(self, notifier: FakeNotifier | None = None) -> None:
        self.cwd = "/homeassistant"
        self.connected = True
        self.agent_info = {"name": "OpenCode"}
        self.active_session_id = "sess-1"
        self.env: dict[str, str] = {}
        self.notifier = notifier
        self._view_checker = None
        self.restriction_getter = None

    def subscribe(self, _cb, **_kw):
        return lambda: None

    def set_view_checker(self, checker) -> None:
        self._view_checker = checker

    def set_model_restrictions(self, getter) -> None:
        self.restriction_getter = getter

    def check_model_allowed(self, user_id, is_admin, model_ref) -> bool:
        return True

    def allowed_models(self, user_id, is_admin):
        return None

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def new_session(self, **_kwargs) -> dict:
        return {}

    def snapshot(self, **_kwargs) -> dict:
        return {
            "connected": True,
            "agentInfo": self.agent_info,
            "workingDir": self.cwd,
            "sessionId": self.active_session_id,
            "sessions": [],
            "configOptions": [],
            "timeline": [],
            "queuedPrompts": [],
            "pendingPermissions": [],
            "btwItems": [],
        }


class VisibilityWiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_set_visible_updates_view_checker(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        options = root / "options.json"
        options.write_text(json.dumps({"notify_service": ""}), encoding="utf-8")
        notifier = FakeNotifier()
        client_fake = FakeOCClient(notifier=notifier)
        mgr = SettingsManager(
            options_path=options,
            config_path=root / "opencode.json",
            model_restrictions_path=root / "model_restrictions.json",
            supervisor_token="",
            http_post=FakePoster(),
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SUPERVISOR_TOKEN", None)
            os.environ.pop("OC_PER_USER_CHATS", None)
            app = server.create_app(acp=client_fake, ttyd_url="", settings=mgr)

        self.assertIs(mgr.notifier, notifier)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)

        async def wait_until(predicate) -> bool:
            for _ in range(100):
                if predicate():
                    return True
                await asyncio.sleep(0.02)
            return predicate()

        ws = await client.ws_connect("/ws")
        self.assertEqual((await ws.receive_json()).get("type"), "state_sync")
        sid = client_fake.active_session_id
        self.assertTrue(await wait_until(lambda: bool(client_fake._view_checker(sid))))

        # Hidden screen -> not viewed
        await ws.send_json({"type": "set_visible", "visible": False})
        self.assertTrue(await wait_until(lambda: not client_fake._view_checker(sid)))

        # Visible again -> viewed
        await ws.send_json({"type": "set_visible", "visible": True})
        self.assertTrue(await wait_until(lambda: client_fake._view_checker(sid)))

        await ws.close()


if __name__ == "__main__":
    unittest.main()
