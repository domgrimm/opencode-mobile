"""Tests for the nightly Home Assistant health report script."""

from __future__ import annotations

import datetime as dt
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "opencode-mobile" / "rootfs" / "usr" / "local" / "bin" / "opencode-health-report"


def load_module():
    loader = importlib.machinery.SourceFileLoader("opencode_health_report", str(SCRIPT))
    spec = importlib.util.spec_from_loader("opencode_health_report", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


health_report = load_module()

SAMPLE_OUTPUT = "\n".join(
    [
        '{"type":"step_start","timestamp":1797657892811,"sessionID":"ses_sample","part":{"id":"prt_1","sessionID":"ses_sample","messageID":"msg_1","type":"step-start"}}',
        '{"type":"text","timestamp":1797657892819,"sessionID":"ses_sample","part":{"id":"prt_2","sessionID":"ses_sample","messageID":"msg_1","type":"text","text":"Stub reply: health summary please","time":{"start":1797657892816,"end":1797657892819}}}',
        '{"type":"step_finish","timestamp":1797657892823,"sessionID":"ses_sample","part":{"id":"prt_3","sessionID":"ses_sample","messageID":"msg_1","type":"step-finish","reason":"stop","cost":0,"tokens":{"input":0,"output":0,"reasoning":0,"cache":{"read":0,"write":0}}}}',
    ]
)
ERROR_OUTPUT = (
    '{"type":"error","timestamp":1797657898055,"sessionID":"ses_sample",'
    '"error":{"type":"provider.no-route","message":"Model unavailable: stub/missing"}}'
)


class TestParseOpenCodeJson(unittest.TestCase):
    def test_extracts_final_text(self) -> None:
        self.assertEqual(
            health_report.parse_opencode_json(SAMPLE_OUTPUT),
            "Stub reply: health summary please",
        )

    def test_empty_or_missing_text(self) -> None:
        self.assertEqual(health_report.parse_opencode_json(""), "")
        self.assertEqual(health_report.parse_opencode_json(ERROR_OUTPUT), "")
        self.assertEqual(
            health_report.parse_opencode_json(
                '{"type":"text","part":{"type":"text","text":"   "}}'
            ),
            "",
        )

    def test_ignores_non_json_and_joins_multiple_text_parts(self) -> None:
        output = "\n".join(
            [
                "not json",
                '{"type":"text","part":{"type":"text","text":"First"}}',
                '{"type":"tool","part":{"type":"tool","text":"ignored"}}',
                '{"type":"text","part":{"type":"text","text":"Second"}}',
            ]
        )
        self.assertEqual(health_report.parse_opencode_json(output), "First\nSecond")


class TestSecondsUntilNextRun(unittest.TestCase):
    def test_same_day(self) -> None:
        now = dt.datetime(2026, 12, 19, 1, 30, 0)
        self.assertEqual(health_report.seconds_until_next_run(now), 5400)

    def test_after_run_time_rolls_to_tomorrow(self) -> None:
        now = dt.datetime(2026, 12, 19, 15, 0, 0)
        self.assertEqual(health_report.seconds_until_next_run(now), 12 * 3600)

    def test_exact_run_time_schedules_next_day(self) -> None:
        now = dt.datetime(2026, 12, 19, 3, 0, 0)
        self.assertEqual(health_report.seconds_until_next_run(now), 24 * 3600)

    def test_custom_minute(self) -> None:
        now = dt.datetime(2026, 12, 19, 3, 0, 0)
        self.assertEqual(health_report.seconds_until_next_run(now, hour=4, minute=15), 4500)


if __name__ == "__main__":
    unittest.main()
