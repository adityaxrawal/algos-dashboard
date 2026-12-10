"""Fix plan P2-8: each nightly step records the JSON summary its command printed (requests, rows, failures, ...), so the
status file says what a night did, not only exit codes. Large summaries are cut to their keys."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

from algo_dashboard.ops.nightly import run_nightly, summary_from_output

TODAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 16, 30, tzinfo=timezone.utc)


def test_the_last_json_object_in_a_steps_output_is_its_summary():
    text = 'INFO starting\n{"bhavcopy": {"ok": 1}}\nINFO more\n{\n  "bhavcopy": {"ok": 5, "error": 1}\n}\n'
    assert summary_from_output(text) == {"bhavcopy": {"ok": 5, "error": 1}}


def test_output_without_json_has_no_summary():
    assert summary_from_output("cached 2000 instruments for NSE_EQ\n") is None


def test_a_large_summary_keeps_only_its_keys():
    big = json.dumps({"results": ["x" * 100] * 100, "state": "done"}, indent=2)
    assert summary_from_output(big) == {"truncated": True, "keys": ["results", "state"]}


def test_each_step_records_its_own_summary(tmp_path):
    class R:
        def capture(self, argv):
            return 0, ""

        def run(self, argv, log, timeout_s=None):
            if argv[1] == "nse-fetch":
                log.write(json.dumps({"bhavcopy": {"ok": 3, "error": 1}}, indent=2) + "\n")
            return 0

    st = run_nightly(tmp_path, "algod", R(), now=lambda: NOW, today=TODAY, sleep=lambda s: None)
    by = {s["name"]: s for s in st["steps"]}
    assert by["nse-fetch"]["summary"] == {"bhavcopy": {"ok": 3, "error": 1}}
    assert "summary" not in by["nse-prices"]
