"""Scheduled prompt (OpenCode automation) bridge command tests."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "opencode-mobile" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
_FALLBACK = Path("/tmp/opencode/bridge")
if _FALLBACK.is_dir() and str(_FALLBACK) not in sys.path:
    sys.path.append(str(_FALLBACK))

import server  # noqa: E402


def raw_automation(automation_id: str = "aut_1", **overrides) -> dict:
    info = {
        "id": automation_id,
        "name": "Daily summary",
        "projectID": "p",
        "directory": "/tmp",
        "sessionID": "ses_1",
        "trigger": {"type": "cron", "cron": "0 9 * * *", "tz": "UTC"},
        "tz": "UTC",
        "action": {"type": "prompt", "prompt": "Summarize today", "to": {"session": "ses_1"}},
        "status": "active",
        "runCount": 3,
        "time": {"created": 1, "updated": 2},
        "nextDueAt": 123,
        "lastRunAt": 456,
        "lastOutcome": "fired",
    }
    info.update(overrides)
    return info


class FakeAutomationClient:
    def __init__(self, items: list[dict] | None = None) -> None:
        self.items = list(items if items is not None else [raw_automation()])
        self.calls: list[tuple] = []
        self.sessions = 0

    async def new_session(self, **_kwargs) -> dict:
        self.sessions += 1
        return {"sessionId": "ses_new"}

    async def list_automations(self) -> list[dict]:
        self.calls.append(("list",))
        return [dict(item) for item in self.items]

    async def create_automation(self, payload: dict) -> dict:
        self.calls.append(("create", payload))
        info = raw_automation(
            "aut_new",
            name=payload["name"],
            sessionID=payload["sessionID"],
            trigger=payload["trigger"],
            action=payload["action"],
        )
        self.items.append(info)
        return info

    async def update_automation(self, automation_id: str, patch: dict) -> dict:
        self.calls.append(("update", automation_id, patch))
        for item in self.items:
            if item["id"] == automation_id:
                item.update(patch)
                return item
        raise RuntimeError("Automation not found")

    async def delete_automation(self, automation_id: str) -> None:
        self.calls.append(("delete", automation_id))
        self.items = [item for item in self.items if item["id"] != automation_id]

    async def pause_automation(self, automation_id: str) -> dict:
        self.calls.append(("pause", automation_id))
        for item in self.items:
            if item["id"] == automation_id:
                item["status"] = "paused"
                return item
        raise RuntimeError("Automation not found")

    async def resume_automation(self, automation_id: str) -> dict:
        self.calls.append(("resume", automation_id))
        for item in self.items:
            if item["id"] == automation_id:
                item["status"] = "active"
                return item
        raise RuntimeError("Automation not found")


class ScheduledPromptBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def _dispatch(
        self,
        client: FakeAutomationClient,
        data: dict,
        *,
        is_admin: bool = True,
    ) -> tuple[list[dict], list[dict]]:
        sent: list[dict] = []
        broadcasts: list[dict] = []

        async def send_json(payload: dict) -> None:
            sent.append(payload)

        async def broadcast_all(payload: dict) -> None:
            broadcasts.append(payload)

        await server._dispatch_ws_command(
            client,
            None,
            broadcast_all,
            send_json,
            data,
            is_admin=is_admin,
        )
        return sent, broadcasts

    async def test_list_normalizes_and_broadcasts_state(self) -> None:
        client = FakeAutomationClient()
        sent, broadcasts = await self._dispatch(client, {"type": "automations_list"})
        self.assertEqual(sent, [])
        self.assertEqual(len(broadcasts), 1)
        state = broadcasts[0]
        self.assertEqual(state["type"], "automations_state")
        self.assertEqual(
            state["automations"],
            [
                {
                    "id": "aut_1",
                    "name": "Daily summary",
                    "trigger": {"type": "cron", "cron": "0 9 * * *"},
                    "prompt": "Summarize today",
                    "sessionID": "ses_1",
                    "status": "active",
                    "nextDueAt": 123,
                    "runCount": 3,
                    "lastRunAt": 456,
                    "lastOutcome": "fired",
                }
            ],
        )

    async def test_create_makes_session_and_posts_prompt_action_targeting_it(self) -> None:
        client = FakeAutomationClient(items=[])
        sent, broadcasts = await self._dispatch(
            client,
            {
                "type": "automation_create",
                "name": "Weekly check",
                "trigger": {"type": "every", "every": "1 day", "tz": "Europe/Berlin"},
                "prompt": "Check the weekly report",
            },
        )
        self.assertEqual(sent, [])
        self.assertEqual(client.sessions, 1)
        create_calls = [call for call in client.calls if call[0] == "create"]
        self.assertEqual(len(create_calls), 1)
        self.assertEqual(
            create_calls[0][1],
            {
                "name": "Weekly check",
                "trigger": {"type": "every", "every": "1 day"},
                "action": {
                    "type": "prompt",
                    "prompt": "Check the weekly report",
                    "to": {"session": "ses_new"},
                },
                "sessionID": "ses_new",
            },
        )
        self.assertEqual(broadcasts[-1]["type"], "automations_state")
        self.assertEqual(broadcasts[-1]["automations"][0]["sessionID"], "ses_new")

    async def test_update_preserves_target_and_pause_resume_delete(self) -> None:
        client = FakeAutomationClient()
        sent, broadcasts = await self._dispatch(
            client,
            {
                "type": "automation_update",
                "id": "aut_1",
                "name": "Renamed",
                "trigger": {"type": "every", "every": "2 hours"},
                "prompt": "New prompt",
            },
        )
        self.assertEqual(sent, [])
        update_call = [call for call in client.calls if call[0] == "update"][0]
        self.assertEqual(
            update_call[2],
            {
                "name": "Renamed",
                "trigger": {"type": "every", "every": "2 hours"},
                "action": {"type": "prompt", "prompt": "New prompt", "to": {"session": "ses_1"}},
            },
        )
        self.assertEqual(broadcasts[-1]["automations"][0]["prompt"], "New prompt")

        _, broadcasts = await self._dispatch(client, {"type": "automation_pause", "id": "aut_1"})
        self.assertEqual(broadcasts[-1]["automations"][0]["status"], "paused")
        _, broadcasts = await self._dispatch(client, {"type": "automation_resume", "id": "aut_1"})
        self.assertEqual(broadcasts[-1]["automations"][0]["status"], "active")
        _, broadcasts = await self._dispatch(client, {"type": "automation_delete", "id": "aut_1"})
        self.assertEqual(broadcasts[-1]["automations"], [])

    async def test_non_admins_cannot_use_automation_commands(self) -> None:
        client = FakeAutomationClient()
        commands = [
            {"type": "automations_list"},
            {"type": "automation_create", "name": "N", "trigger": {"type": "cron", "cron": "0 9 * * *"}, "prompt": "P"},
            {"type": "automation_update", "id": "aut_1", "name": "X"},
            {"type": "automation_delete", "id": "aut_1"},
            {"type": "automation_pause", "id": "aut_1"},
            {"type": "automation_resume", "id": "aut_1"},
        ]
        for command in commands:
            sent, broadcasts = await self._dispatch(client, command, is_admin=False)
            self.assertEqual(len(sent), 1, command)
            self.assertEqual(sent[0]["type"], "error", command)
            self.assertIn("Administrator", sent[0]["error"], command)
            self.assertEqual(broadcasts, [], command)
        self.assertEqual(client.calls, [])
        self.assertEqual(client.sessions, 0)

    async def test_validation_rejects_bad_create_and_update(self) -> None:
        client = FakeAutomationClient()
        sent, broadcasts = await self._dispatch(
            client,
            {"type": "automation_create", "name": "", "trigger": {"type": "cron", "cron": "0 9 * * *"}, "prompt": "P"},
        )
        self.assertEqual(sent[-1]["type"], "error")
        self.assertEqual(broadcasts, [])
        self.assertEqual(client.sessions, 0)

        sent, broadcasts = await self._dispatch(client, {"type": "automation_update", "id": "aut_1"})
        self.assertEqual(sent[-1]["type"], "error")
        self.assertEqual(broadcasts, [])


if __name__ == "__main__":
    unittest.main()
