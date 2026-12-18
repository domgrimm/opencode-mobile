"""Guardrails for the per-reply Copy button in the assistant bubble."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / "antigravity-mobile"
APP_JS = ADDON / "app" / "static" / "app.js"
STYLE_CSS = ADDON / "app" / "static" / "style.css"


class ReplyCopyButtonTests(unittest.TestCase):
    def test_assistant_bubble_renders_copy_action_with_timestamp(self) -> None:
        js = APP_JS.read_text(encoding="utf-8")
        helper_start = js.index("function populateAssistantBubble(div, item) {")
        helper_end = js.index("\n  }", helper_start)
        helper_block = js[helper_start:helper_end]
        self.assertIn('footer.className = "msg-actions"', helper_block)
        self.assertIn('copyBtn.className = "msg-copy-btn"', helper_block)
        self.assertIn('copyBtn.setAttribute("aria-label", "Copy reply")', helper_block)
        self.assertIn("await copyTextFallback(item.text)", helper_block)
        self.assertIn('copyBtn.textContent = "Copied"', helper_block)
        self.assertIn("createMessageTimeEl(item.timestamp)", helper_block)
        self.assertIn("if (item.text)", helper_block)

        start = js.index('} else if (item.type === "assistant") {')
        end = js.index("frag.appendChild(div);", start)
        timeline_block = js[start:end]
        self.assertIn("populateAssistantBubble(div, item);", timeline_block)

    def test_copy_button_has_styles(self) -> None:
        css = STYLE_CSS.read_text(encoding="utf-8")
        self.assertIn(".msg-actions {", css)
        self.assertIn(".msg-copy-btn {", css)
        self.assertIn(".msg-actions .msg-time {", css)


if __name__ == "__main__":
    unittest.main()
