"""Fix plan P2-7 (as decided 2026-12-10): the CLI reads the Dhan token's expiry from the JWT itself, with no network
call, so the 08:00 morning check alerts on it (red when expired, amber under 6 h) and the nightly warns at its start
when the token will lapse during the run. The token itself is never printed or logged."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from algo_dashboard.data.token_expiry import token_expiry, token_facts
from algo_dashboard.services.data_health import _summary

NOW = datetime(2026, 12, 10, 2, 30, tzinfo=timezone.utc)  # 08:00 IST


def _jwt(exp: datetime) -> str:
    def enc(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'HS512', 'typ': 'JWT'})}.{enc({'dhanClientId': '1000000001', 'exp': int(exp.timestamp())})}.c2ln"


def test_reads_exp_from_the_token():
    exp = NOW + timedelta(hours=3)
    assert token_expiry(_jwt(exp)) == exp


@pytest.mark.parametrize("bad", ["", "not-a-jwt", "a.b.c", "a.e30.c"])  # e30 = "{}": no exp
def test_a_token_without_a_readable_exp_gives_none(bad):
    assert token_expiry(bad) is None


def test_facts_match_the_dashboard_shape_and_never_carry_the_token():
    token = _jwt(NOW + timedelta(hours=3))
    facts = token_facts(token, NOW)
    assert facts == {"configured": True, "valid": True, "expires_at": "2026-12-10T11:00:00+05:30", "hours_left": 3.0}
    assert token not in json.dumps(facts)
    assert token_facts("", NOW)["configured"] is False


def test_an_expired_token_is_red_and_one_under_6_hours_is_amber():
    assert _summary([], {"state": "ok"}, token_facts(_jwt(NOW - timedelta(minutes=1)), NOW))["red"] == ["token"]
    s = _summary([], {"state": "ok"}, token_facts(_jwt(NOW + timedelta(hours=2)), NOW))
    assert s["amber"] == ["token"] and s["red"] == []


def test_cli_data_health_reads_the_token_and_alerts_on_it(tmp_path, monkeypatch, capsys):
    from algo_dashboard import cli
    from algo_dashboard.clock import ReplayClock

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DHAN_CLIENT_ID", "1000000001")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", _jwt(NOW - timedelta(hours=1)))
    monkeypatch.setattr(cli, "_clock", lambda: ReplayClock(NOW))
    monkeypatch.setattr("algo_dashboard.data.calendar.OFFICIAL_THROUGH", datetime(9999, 12, 31).date())
    with pytest.raises(SystemExit) as exc:
        cli.main(["data-health"])
    out = capsys.readouterr().out
    assert exc.value.code == 1 and "token: expired" in out and "eyJ" not in out


def test_nightly_warns_at_start_when_the_token_lapses_during_the_run(tmp_path):
    from algo_dashboard.ops.nightly import run_nightly

    class R:
        def capture(self, argv):
            return 0, ""

        def run(self, argv, log, timeout_s=None):
            return 0

    st = run_nightly(tmp_path, "algod", R(), now=lambda: NOW, today=NOW.date(), sleep=lambda s: None,
                     token_expires_at=NOW + timedelta(minutes=30))
    assert "token" in st["warnings"][0] and "lapses" in st["warnings"][0]
    log = (tmp_path / "logs" / f"nightly-{NOW.date().isoformat()}.log").read_text()
    assert "lapses" in log
    ok = run_nightly(tmp_path, "algod", R(), now=lambda: NOW, today=NOW.date(), sleep=lambda s: None,
                     token_expires_at=NOW + timedelta(hours=20))
    assert ok.get("warnings", []) == []
