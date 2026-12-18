"""Integration test: per-user screen visibility feeds the adapter view checker."""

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
from settings_manager import SettingsManager  # noqa: E402


class FakeNotifier:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def notify(self, title: str, message: str) -> bool:
        self.calls.append((title, message))
        return True


class FakeOCClient:
    def __init__(self, notifier: FakeNotifier) -> None:
        self.cwd = "/homeassistant"
        self.connected = True
        self.agent_info = {"name": "OpenCode"}
        self.active_session_id = None
        self.env: dict[str, str] = {}
        self.notifier = notifier
        self._view_checker = None
        self._owners: dict[str, str] = {}
        self._next = 0
        self._restrictions = None

    def subscribe(self, _cb, **_kw):
        return lambda: None

    def set_view_checker(self, checker) -> None:
        self._view_checker = checker

    def set_model_restrictions(self, getter) -> None:
        self._restrictions = getter

    def check_model_allowed(self, user_id, is_admin, model_ref) -> bool:
        return True

    def allowed_models(self, user_id, is_admin):
        return None

    def _is_session_viewed(self, sid: str | None) -> bool:
        if not sid or self._view_checker is None:
            return False
        return bool(self._view_checker(sid))

    def can_access_session(self, sid, *, user_id=None, is_admin=True) -> bool:
        if user_id is None:
            return True
        uid = (user_id or "").strip()
        if not uid or not sid:
            return False
        owner = self._owners.get(sid, "")
        if not owner:
            return bool(is_admin)
        return owner == uid

    def has_session_state(self, sid: str | None) -> bool:
        return bool(sid and sid in self._owners)

    def snapshot(self, *, session_id=None, user_id=None, is_admin=True) -> dict:
        sid = session_id
        return {
            "connected": True,
            "agentInfo": self.agent_info,
            "workingDir": self.cwd,
            "sessionId": sid,
            "configOptions": [],
            "timeline": [],
            "queuedPrompts": [],
            "pendingPermissions": [],
            "btwItems": [],
        }

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def new_session(self, mode_id=None, *, user_id=None, is_admin=True) -> dict:
        self._next += 1
        sid = f"sess-{self._next}"
        self._owners[sid] = (user_id or "").strip()
        if user_id is None:
            self.active_session_id = sid
        return self.snapshot(session_id=sid, user_id=user_id, is_admin=is_admin)

    async def load_session(self, sid, title=None, *, user_id=None, is_admin=True) -> dict:
        return self.snapshot(session_id=sid, user_id=user_id, is_admin=is_admin)

    async def list_sessions(self, *, user_id=None, is_admin=True) -> list[dict]:
        return [
            {"sessionId": sid, "title": "Chat"}
            for sid, owner in self._owners.items()
            if user_id is None or owner == user_id or (is_admin and not owner)
        ]


class FakePoster:
    async def __call__(self, _path, _payload):
        return 200, {"result": "ok"}


class PerUserNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_per_user_view_checker_follows_screen_visibility(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        options = root / "options.json"
        options.write_text(
            json.dumps(
                {
                    "per_user_chats": True,
                    "allowed_non_admin_users": ["alice"],
                    "notify_service": "notify.mobile_app_phone",
                }
            ),
            encoding="utf-8",
        )
        notifier = FakeNotifier()
        fake = FakeOCClient(notifier)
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
            app = server.create_app(acp=fake, ttyd_url="", settings=mgr)

        self.assertIs(mgr.notifier, notifier)
        tc = TestClient(TestServer(app))
        await tc.start_server()
        self.addAsyncCleanup(tc.close)

        async def wait_until(predicate) -> bool:
            for _ in range(100):
                if predicate():
                    return True
                await asyncio.sleep(0.02)
            return predicate()

        async def recv_type(ws, msg_type: str) -> dict:
            while True:
                msg = await ws.receive_json()
                if msg.get("type") == msg_type:
                    return msg

        ws = await tc.ws_connect("/ws", headers={"X-Remote-User-Id": "u-alice"})
        sync = await recv_type(ws, "state_sync")
        sid = sync["state"]["sessionId"]
        self.assertEqual(sid, "sess-1")
        self.assertTrue(await wait_until(lambda: fake._is_session_viewed(sid)))

        # Visible screen viewing the chat -> viewed
        await ws.send_json({"type": "sync"})
        await recv_type(ws, "state_sync")
        self.assertTrue(await wait_until(lambda: fake._is_session_viewed(sid)))

        # Backgrounded/locked screen still connected -> chat is no longer viewed
        await ws.send_json({"type": "set_visible", "visible": False})
        self.assertTrue(await wait_until(lambda: not fake._is_session_viewed(sid)))

        # Returning to the app marks the chat viewed again
        await ws.send_json({"type": "set_visible", "visible": True})
        self.assertTrue(await wait_until(lambda: fake._is_session_viewed(sid)))

        await ws.close()


if __name__ == "__main__":
    unittest.main()
