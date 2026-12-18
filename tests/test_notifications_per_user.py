"""Integration test: completion notifications + visibility in per_user_chats mode."""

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
APP_DIR = ROOT / "antigravity-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import server  # noqa: E402
from acp_client import ACPClient  # noqa: E402
from settings_manager import SettingsManager  # noqa: E402

FAKE_ACP = r"""
import json, sys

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
        send({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": sid,
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done"}},
        }})
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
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
    async def __call__(self, _path, _payload):
        return 200, {"result": "ok"}


class PerUserNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_per_user_notifications_follow_screen_visibility(self) -> None:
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
        acp = ACPClient(
            cwd=str(root),
            command=[sys.executable, "-u", "-c", FAKE_ACP],
            clean_command=[sys.executable, "-u", "-c", "pass"],
            meta_path=root / "meta.json",
            env=dict(os.environ),
            notifier=notifier,
        )
        mgr = SettingsManager(
            home=str(root),
            options_path=options,
            supervisor_token="",
            runner=FakeRunner(),
            http_post=FakePoster(),
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SUPERVISOR_TOKEN", None)
            os.environ.pop("AGY_PER_USER_CHATS", None)
            app = server.create_app(acp=acp, ttyd_url="", settings=mgr)

        tc = TestClient(TestServer(app))
        await tc.start_server()
        self.addAsyncCleanup(tc.close)

        async def wait_until(predicate) -> bool:
            for _ in range(100):
                if predicate():
                    return True
                await asyncio.sleep(0.02)
            return predicate()

        async def flush_notifications() -> None:
            for _ in range(50):
                tasks = list(acp._notify_tasks)
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
                await asyncio.sleep(0.01)
                if not acp._notify_tasks:
                    return

        async def recv_type(ws, msg_type: str) -> dict:
            while True:
                msg = await ws.receive_json()
                if msg.get("type") == msg_type:
                    return msg

        ws = await tc.ws_connect("/ws", headers={"X-Remote-User-Id": "u-alice"})
        sync = await recv_type(ws, "state_sync")
        sid = sync["state"]["sessionId"]
        self.assertEqual(sid, "sess-1")
        self.assertTrue(await wait_until(lambda: acp._is_session_viewed(sid)))

        # Visible screen viewing the chat -> no notification on turn end
        await ws.send_json({"type": "prompt", "text": "ping"})
        await recv_type(ws, "turn_end")
        await flush_notifications()
        self.assertEqual(notifier.calls, [])

        # Backgrounded/locked screen still connected -> chat is no longer viewed
        await ws.send_json({"type": "set_visible", "visible": False})
        self.assertTrue(await wait_until(lambda: not acp._is_session_viewed(sid)))

        await ws.send_json({"type": "prompt", "text": "ping again"})
        await recv_type(ws, "turn_end")
        await flush_notifications()
        self.assertIn(("Antigravity", "Finished: New Chat"), notifier.calls)

        # Returning to the app marks the chat viewed again
        await ws.send_json({"type": "set_visible", "visible": True})
        self.assertTrue(await wait_until(lambda: acp._is_session_viewed(sid)))

        await ws.close()


if __name__ == "__main__":
    unittest.main()
