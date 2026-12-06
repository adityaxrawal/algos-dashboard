"""Frontend plan F3 — MIS-2: the research pipeline (preregs, ledger, register, reports, hold-out) read from the files that
already hold it. Read-only (owner decision 2026-12-05); no second source of truth.

The golden tests run against the real M20 records in docs/research.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests
import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn

import algo_dashboard.api as api_mod
from algo_dashboard.errors import AppError
from algo_dashboard.research.mdhtml import render
from algo_dashboard.services import research_pipeline as rp

env = _api.env
REAL = Path(__file__).resolve().parents[1] / "docs" / "research"


# --- markdown → safe HTML -------------------------------------------------------------------------------------------


def test_render_escapes_html_and_scripts():
    html = render(
        "# T <script>alert(1)</script>\n\n<img src=x onerror=alert(1)> **bold** `a<b`"
    )
    assert (
        "<script" not in html
        and "<img" not in html
        and "onerror" not in html.replace("&lt;img src=x onerror=alert(1)&gt;", "")
    )
    assert (
        "<strong>bold</strong>" in html
        and "<code>a&lt;b</code>" in html
        and "<h1>" in html
    )


def test_render_links_only_http_or_relative_markdown():
    html = render(
        "[ok](https://example.com/a?b=1&c=2) [bad](javascript:alert(1)) [rel](other.md)"
    )
    assert (
        '<a href="https://example.com/a?b=1&amp;c=2" rel="noopener noreferrer" target="_blank">ok</a>'
        in html
    )
    assert (
        "javascript:" not in html and 'href="other.md"' not in html
    )  # relative links are shown as text, not followed
    assert "bad" in html and "rel" in html


def test_render_tables_lists_code_and_quotes():
    md = "| a | b |\n|---|---|\n| 1 | **2** |\n\n- one\n- two\n\n1. x\n2. y\n\n```\nraw <b>\n```\n\n> quoted\n"
    html = render(md)
    assert (
        "<table>" in html
        and "<th>a</th>" in html
        and "<td><strong>2</strong></td>" in html
    )
    assert html.count("<li>") == 4 and "<ul>" in html and "<ol>" in html
    assert "<pre><code>raw &lt;b&gt;\n</code></pre>" in html and "<blockquote>" in html


# --- golden: the real M20 records -----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def real():
    return rp.collect(REAL)


def _card(real, pid):
    return next(c for c in real["preregs"] if c["id"] == pid)


def test_real_preregs_are_all_listed_with_title_and_approval(real):
    ids = {c["id"] for c in real["preregs"]}
    assert {
        "eq-mom-12-1",
        "eq-lowvol",
        "eq-52wh",
        "eq-rev-5d",
        "eq-intraday-mom",
        "eq-sleeve",
    } <= ids and "README" not in ids
    c = _card(real, "eq-mom-12-1")
    assert (
        c["approved"] == "2026-12-05"
        and "12-month winners" in c["title"]
        and c["kind"] == "signal"
    )


def test_real_signal_outcomes_come_from_the_ledger_and_register(real):
    mom = _card(real, "eq-mom-12-1")
    assert (
        mom["outcome"] == "accepted"
        and mom["signal"]["decision"] == "pass"
        and mom["signal"]["accepted"] is True
    )
    assert "IC 0.0595" in mom["signal"]["result"] and mom["signal"]["horizon"] == 21
    assert _card(real, "eq-rev-5d")["outcome"] == "failed"
    # the intraday signal passed at first, then a correction run failed it: the latest row wins
    assert _card(real, "eq-intraday-mom")["signal"]["decision"] == "fail"


def test_real_strategy_prereg_shows_the_failed_gate_trials_and_checks(real):
    s = _card(real, "eq-sleeve")
    assert (
        s["kind"] == "strategy" and s["gate"] == "failed" and s["outcome"] == "failed"
    )
    # distinct configs in the ledger; the §6.2 report adds the 5 signal-stage trials (32)
    assert s["trials"] == 27 and s["strategy_ids"] == ["equity-sleeve"]
    fails = {c["check"] for c in s["checks"] if c["result"] == "fail"}
    assert (
        any("OOS net Sharpe" in f for f in fails)
        and any("PBO" in f for f in fails)
        and any("drawdown" in f.lower() for f in fails)
    )
    passes = [c for c in s["checks"] if c["result"] == "pass"]
    assert len(passes) >= 4 and all(
        c["value"] and c["threshold"] for c in s["checks"][:3]
    )
    assert any(
        c["result"] == "untestable" for c in s["checks"]
    )  # the stress replay is not built until M21
    assert [st["key"] for st in s["steps"]] == ["approved", "strategy", "holdout"]
    assert {st["key"]: st["state"] for st in s["steps"]}["holdout"] == "fail"


def test_real_register_and_holdout(real):
    reg = real["register"]
    assert {r["id"] for r in reg} == {"momentum-12-1", "low-vol-252", "high-52w"}
    assert all(r["evidence"].endswith(".md") and r["horizon"] == 21 for r in reg)
    h = real["holdout"]
    assert h["default_start"] == "2025-12-01"
    assert (
        h["strategies"][0]["strategy_id"] == "equity-sleeve"
        and h["strategies"][0]["status"] == "failed"
    )


def test_real_reports_are_linked_to_their_prereg(real):
    assert any(
        r.startswith("eq-mom-12-1-001") for r in _card(real, "eq-mom-12-1")["reports"]
    )
    assert (
        "eq-sleeve-strategy-equity-sleeve-027.md" in _card(real, "eq-sleeve")["reports"]
    )
    assert len(_card(real, "eq-intraday-mom")["reports"]) == 2


def test_real_ledger_view_counts_trials_without_dumping_configs():
    v = rp.ledger_view(REAL, "eq-sleeve")
    assert (
        v["trials"] == 27
        and v["rows"][0]["config_hash"]
        and "config" not in v["rows"][0]
    )
    assert v["by_decision"]["trial"] == 27 and v["by_decision"]["fail"] == 1


def test_real_report_renders_to_safe_html_with_its_tables():
    out = rp.report_html(REAL, "eq-sleeve-strategy-equity-sleeve-027.md")
    assert (
        out["title"].startswith("eq-sleeve")
        and "<table>" in out["html"]
        and "<script" not in out["html"]
    )


# --- safety ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "../ledger.md",
        "..%2Fledger.md",
        "a/b.md",
        "x.txt",
        "eq-sleeve-strategy-equity-sleeve-027.md/../x",
        "",
    ],
)
def test_report_names_cannot_escape_the_reports_folder(name):
    with pytest.raises(AppError) as e:
        rp.report_html(REAL, name)
    assert e.value.http_status in (400, 404)


def test_unknown_prereg_is_404():
    with pytest.raises(AppError) as e:
        rp.prereg_html(REAL, "nope")
    assert e.value.http_status == 404


# --- synthetic edge cases -------------------------------------------------------------------------------------------


def _mini(tmp_path, approved=True):
    (tmp_path / "prereg").mkdir(parents=True)
    (tmp_path / "reports").mkdir()
    head = "Date: 2026-12-05 · Sleeve: equity · Author: x" + (
        " · Approved by the owner 2026-12-05" if approved else ""
    )
    (tmp_path / "prereg" / "sig-a.md").write_text(
        f"# sig-a: a title\n\n{head}\n\n## Hypothesis\ntext\n"
    )
    (tmp_path / "prereg" / "README.md").write_text("# Pre-registrations\n")
    (tmp_path / "ledger.md").write_text(
        "# L\n\n| date | prereg | run | config | what changed | window | result | decision |\n|---|---|---|---|---|---|---|---|\n"
    )
    (tmp_path / "signals.md").write_text(
        "# S\n\n| id | version | horizon | kind | accepted | evidence | rationale |\n|---|---|---|---|---|---|---|\n"
    )
    return tmp_path


def test_unapproved_prereg_is_a_draft(tmp_path):
    c = rp.collect(_mini(tmp_path, approved=False))["preregs"][0]
    assert (
        c["approved"] is None
        and c["outcome"] == "draft"
        and c["steps"][0]["state"] == "pending"
    )


def test_approved_prereg_with_no_runs_is_open(tmp_path):
    c = rp.collect(_mini(tmp_path))["preregs"][0]
    assert (
        c["outcome"] == "open" and c["trials"] == 0 and c["signal"]["decision"] is None
    )


def test_missing_files_do_not_raise(tmp_path):
    out = rp.collect(tmp_path)
    assert (
        out["preregs"] == []
        and out["register"] == []
        and out["holdout"]["strategies"] == []
    )


# --- HTTP -----------------------------------------------------------------------------------------------------------


def test_http_endpoints(env, monkeypatch):
    monkeypatch.setenv("ALGO_RESEARCH_DIR", str(REAL))
    with _LocalUvicorn(api_mod.app) as srv:
        b = srv.base_url + "/api/v1/research"
        j = requests.get(b + "/preregs", timeout=20).json()
        assert (
            {c["id"] for c in j["preregs"]} >= {"eq-sleeve"}
            and j["holdout"]["default_start"] == "2025-12-01"
            and j["register"]
        )
        led = requests.get(
            b + "/ledger", params={"prereg": "eq-sleeve"}, timeout=10
        ).json()
        assert led["by_decision"]["trial"] == 27
        r = requests.get(
            b + "/reports/eq-sleeve-strategy-equity-sleeve-027.md", timeout=10
        ).json()
        assert "<table>" in r["html"]
        assert requests.get(b + "/reports/..%2Fledger.md", timeout=5).status_code in (
            400,
            404,
        )
        d = requests.get(b + "/preregs/eq-sleeve/document", timeout=10).json()
        assert "Hypothesis" in d["html"]
        assert requests.get(b + "/preregs/nope/document", timeout=5).status_code == 404
        # the old per-run routes still work next to the new static ones
        assert requests.get(b, timeout=5).status_code == 200
        assert (
            json.loads(
                requests.get(
                    b + "/binding", params={"strategy_id": "equity-sleeve"}, timeout=5
                ).text
            )["prereg"]
            == "eq-sleeve"
        )
