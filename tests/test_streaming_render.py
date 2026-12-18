"""Guardrails for the streaming fast-path in app.js (only redraw the active bubble)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JS = ROOT / "antigravity-mobile" / "app" / "static" / "app.js"


class StreamingRenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.js = APP_JS.read_text(encoding="utf-8")

    def _case_block(self, event_name: str) -> str:
        start = self.js.index(f'case "{event_name}":')
        end = self.js.index("break;", start)
        return self.js[start:end]

    def test_chunks_use_fast_path_instead_of_full_timeline_render(self) -> None:
        assistant = self._case_block("assistant_chunk")
        thought = self._case_block("thought_chunk")
        self.assertIn('updateStreamingText("assistant")', assistant)
        self.assertNotIn("renderTimeline()", assistant)
        self.assertIn('updateStreamingText("thought")', thought)
        self.assertNotIn("renderTimeline()", thought)

    def test_fast_path_checks_element_identity_and_falls_back(self) -> None:
        m = re.search(r"function updateStreamingText\(role\) \{(.*?)\n  \}\n", self.js, re.S)
        self.assertIsNotNone(m, "updateStreamingText missing")
        body = m.group(1)
        self.assertIn("lastEl.dataset.idx !== String(idx)", body)
        self.assertIn("renderTimeline();", body)
        self.assertIn("populateAssistantBubble(lastEl, item);", body)
        self.assertIn('dataset.idx = String(idx)', self.js)
        # Both top-level bubble types carry the index marker
        self.assertRegex(self.js, r'div\.className = "msg-assistant";\s+div\.dataset\.idx')
        self.assertRegex(self.js, r'details\.className = "thought-card";\s+details\.dataset\.idx')

        # Streaming fast-path uses the same assistant bubble helper as renderTimeline()
        # so the Copy button, Fork footer, code copy wiring, and timestamp stay intact across chunks.
        helper_m = re.search(r"function populateAssistantBubble\(div, item\) \{(.*?)\n  \}\n", self.js, re.S)
        self.assertIsNotNone(helper_m, "populateAssistantBubble missing")
        helper_body = helper_m.group(1)
        self.assertIn("wireCopyButtons(div)", helper_body)
        self.assertIn("msg-copy-btn", helper_body)
        self.assertIn("msg-actions", helper_body)
        self.assertIn("msg-fork-btn", helper_body)
        self.assertIn("createMessageTimeEl(item.timestamp)", helper_body)


if __name__ == "__main__":
    unittest.main()
