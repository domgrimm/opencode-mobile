"""Unit & live integration tests for LoginManager (native Google OAuth flow)."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "antigravity-mobile" / "app"
sys.path.insert(0, str(APP_DIR))

from login_manager import LoginManager  # noqa: E402

FAKE_LOGIN_OK = r"""
import sys
print("Open this link in a browser to log in with Google:\n")
print("  https://accounts.google.com/o/oauth2/auth?client_id=test&state=abc123\n")
print("Then paste the authorization code:")
sys.stdout.flush()
code = sys.stdin.readline().strip()
if code == "VALID_CODE":
    print("Login successful!")
    sys.exit(0)
print("Invalid authorization code")
sys.exit(1)
"""


class TestLoginManager(unittest.IsolatedAsyncioTestCase):
    async def test_mock_oauth_success_and_callback(self) -> None:
        mgr = LoginManager(command=[sys.executable, "-u", "-c", FAKE_LOGIN_OK])
        events: list[dict] = []
        succeeded = False

        async def broadcast(ev: dict) -> None:
            events.append(ev)

        async def on_success() -> None:
            nonlocal succeeded
            succeeded = True

        state = await mgr.start(broadcast)
        self.assertTrue(state["active"])
        self.assertEqual(state["status"], "awaiting_code")
        self.assertEqual(
            state["url"],
            "https://accounts.google.com/o/oauth2/auth?client_id=test&state=abc123",
        )

        final_state = await mgr.submit_code("VALID_CODE", broadcast, on_success=on_success)
        self.assertEqual(final_state["status"], "success")
        self.assertFalse(final_state["active"])
        self.assertTrue(succeeded)

    async def test_mock_oauth_invalid_code_reports_error(self) -> None:
        mgr = LoginManager(command=[sys.executable, "-u", "-c", FAKE_LOGIN_OK])

        async def broadcast(_ev: dict) -> None:
            pass

        await mgr.start(broadcast)
        res = await mgr.submit_code("WRONG_CODE", broadcast)
        self.assertEqual(res["status"], "error")
        self.assertIn("Invalid authorization code", res["error"])

    @unittest.skipUnless(shutil.which("agy"), "agy binary not installed")
    async def test_live_agy_acp_login_extracts_full_oauth_url(self) -> None:
        with tempfile.TemporaryDirectory(prefix="agy-login-test-") as tmp_home:
            mgr = LoginManager(
                command=["agy", "acp", "--login"],
                env={"HOME": tmp_home},
            )
            async def broadcast(_ev: dict) -> None:
                pass

            try:
                state = await mgr.start(broadcast)
                self.assertTrue(state["active"])
                self.assertEqual(state["status"], "awaiting_code")
                self.assertTrue(state["url"].startswith("https://accounts.google.com/o/oauth2/auth?"))
                self.assertIn("code_challenge=", state["url"])
                self.assertIn("state=", state["url"])
            finally:
                await mgr.cancel()


if __name__ == "__main__":
    unittest.main()
