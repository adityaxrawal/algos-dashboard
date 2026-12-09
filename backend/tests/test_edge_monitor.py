"""M23.1 edge-decay monitor (QS-MON-02; owner 2026-12-09, plan §2):
- band = block bootstrap of the §6.2 gate run's stitched OOS daily returns, horizon = the deployment's sessions;
- after each IST session the cumulative net return since start vs the band's 5th–95th percentile, not before 10;
- first session below → alert + size factor 0.5; a later one below while halved → alert + stop with square-off."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from test_deployments import _create, svc  # noqa: F401

from algo_dashboard.services import edge_monitor as em

HASH = "abc123def0"


def _oos(tmp_path, mean=0.001, sd=0.005, n=600, seed=1):
    r = np.random.default_rng(seed).normal(mean, sd, n)
    idx = pd.bdate_range("2020-01-01", periods=n)
    return em.save_oos_returns(tmp_path, HASH, pd.Series(r, index=idx))


def _equity(svc, did, values, start=date(2026, 11, 2)):  # noqa: F811
    day = start
    with svc.db.transaction() as conn:
        for v in values:
            while day.weekday() >= 5:
                day += timedelta(days=1)
            for hh in (5, 9):  # two snapshots a session (UTC): the session's last one counts
                ts = datetime(day.year, day.month, day.day, hh, 0, tzinfo=UTC).isoformat()
                conn.execute("INSERT INTO deployment_pnl (deployment_id, ts, realized, unrealized, equity) VALUES (?, ?, '0', '0', ?)",
                             (did, ts, str(v if hh == 9 else 0)))
            day += timedelta(days=1)
    return day


def test_oos_returns_are_stored_one_per_session_and_reloaded(tmp_path):
    idx = pd.DatetimeIndex(["2024-01-01 09:20", "2024-01-01 15:25", "2024-01-02 15:25"])
    em.save_oos_returns(tmp_path, HASH, pd.Series([0.01, 0.02, -0.01], index=idx))
    got = em.load_oos_returns(tmp_path, HASH)
    assert got is not None and len(got) == 2 and got[0] == pytest.approx(1.01 * 1.02 - 1)
    assert em.load_oos_returns(tmp_path, "missing") is None


def test_band_widens_with_the_horizon_and_is_deterministic(tmp_path):
    r = np.random.default_rng(3).normal(0.001, 0.01, 500)
    lo10, hi10 = em.band(r, 10)
    lo40, hi40 = em.band(r, 40)
    assert lo10 < 0 < hi10 and hi40 - lo40 > hi10 - lo10
    assert em.band(r, 10) == (lo10, hi10)


def test_session_returns_use_the_last_snapshot_of_each_ist_session(svc):  # noqa: F811
    d = _create(svc, capital="100000")
    _equity(svc, d["deployment_id"], [101000, 102000, 99000])
    eq = em.session_equity(svc.db, d["deployment_id"], datetime(2026, 11, 10, 12, tzinfo=UTC))
    assert list(eq.values) == [101000, 102000, 99000]


def test_not_judged_before_ten_sessions_and_without_a_band(svc, tmp_path):  # noqa: F811
    d = _create(svc, capital="100000")
    _equity(svc, d["deployment_id"], [100000] * 9)
    dep = {**d, "config_hash": HASH}
    now = datetime(2026, 12, 1, 12, tzinfo=UTC)
    assert em.evaluate(svc.db, dep, tmp_path, now)["status"] == "no_band"
    _oos(tmp_path)
    out = em.evaluate(svc.db, dep, tmp_path, now)
    assert out["status"] == "warming" and out["sessions"] == 9


def _run_down(svc, tmp_path, values):  # noqa: F811
    d = _create(svc, capital="100000")
    _oos(tmp_path)
    end = _equity(svc, d["deployment_id"], values)
    with svc.db.transaction() as conn:  # the monitor only acts on a deployment linked to a gate's §6.2 pass
        conn.execute("UPDATE deployments SET config_hash = ? WHERE deployment_id = ?", (HASH, d["deployment_id"]))
    return d, datetime(end.year, end.month, end.day, 12, tzinfo=UTC)


def test_inside_the_band_does_nothing(svc, tmp_path):  # noqa: F811
    d, now = _run_down(svc, tmp_path, [100000 * (1.001 ** i) for i in range(1, 13)])
    svc.start(d["deployment_id"])
    acts = em.enforce(svc, tmp_path, now, tested=lambda dep: True)
    assert acts == [] and svc.get(d["deployment_id"])["size_factor"] == 1.0
    assert svc.get(d["deployment_id"])["edge"]["status"] == "inside"


def test_first_breach_halves_and_a_later_one_stops_with_square_off(svc, tmp_path):  # noqa: F811
    d, now = _run_down(svc, tmp_path, [100000 * (0.99 ** i) for i in range(1, 13)])
    did = d["deployment_id"]
    svc.start(did)
    acts = em.enforce(svc, tmp_path, now, tested=lambda dep: True)
    assert acts == [{"deployment_id": did, "action": "halve"}]
    dep = svc.get(did)
    assert dep["size_factor"] == 0.5 and dep["edge"]["status"] == "below" and dep["edge"]["halved_on"]
    assert em.enforce(svc, tmp_path, now, tested=lambda dep: True) == []  # same session: judged once
    _equity(svc, did, [85000], start=now.date() + timedelta(days=1))
    later = now + timedelta(days=3)
    assert em.enforce(svc, tmp_path, later, tested=lambda dep: True) == [{"deployment_id": did, "action": "stop"}]
    assert svc.get(did)["state"] == "stopped"
    with svc.db.connection() as conn:
        rows = [(r["action"], r["actor"], json.loads(r["details_json"])) for r in conn.execute(
            "SELECT action, actor, details_json FROM audit_log WHERE target = ? ORDER BY id", (did,))]
    sf = next(x for x in rows if x[0] == "deployment.size_factor")
    stop = next(x for x in rows if x[0] == "deployment.stop")
    assert sf[1] == "edge-monitor" and "below the band" in sf[2]["reason"]
    assert stop[1] == "edge-monitor" and stop[2]["square_off"] is True and "second" in stop[2]["reason"]


def test_an_untested_deployment_is_never_judged(svc, tmp_path):  # noqa: F811
    d, now = _run_down(svc, tmp_path, [100000 * (0.99 ** i) for i in range(1, 13)])
    assert em.enforce(svc, tmp_path, now, tested=lambda dep: False) == []
    assert svc.get(d["deployment_id"])["size_factor"] == 1.0


def test_restoring_full_size_resets_the_halving_so_a_later_breach_halves_again(svc, tmp_path):  # noqa: F811
    d, now = _run_down(svc, tmp_path, [100000 * (0.99 ** i) for i in range(1, 13)])
    did = d["deployment_id"]
    svc.start(did)
    assert em.enforce(svc, tmp_path, now, tested=lambda dep: True)[0]["action"] == "halve"
    svc.set_size_factor(did, 1.0, reason="reviewed: a known event day, restoring")
    assert "halved_on" not in svc.get(did)["edge"]
    _equity(svc, did, [85000], start=now.date() + timedelta(days=1))
    assert em.enforce(svc, tmp_path, now + timedelta(days=3), tested=lambda dep: True)[0]["action"] == "halve"
    assert svc.get(did)["state"] == "running"


def test_a_session_is_judged_from_15_20_ist_while_the_loop_still_runs(svc):  # noqa: F811
    d = _create(svc, capital="100000")
    end = _equity(svc, d["deployment_id"], [101000, 102000])  # sessions on 2 and 3 Nov 2026
    last = end - timedelta(days=1)
    before = datetime(last.year, last.month, last.day, 9, 45, tzinfo=UTC)  # 15:15 IST
    at = datetime(last.year, last.month, last.day, 9, 50, tzinfo=UTC)  # 15:20 IST
    assert len(em.session_equity(svc.db, d["deployment_id"], before)) == 1
    assert len(em.session_equity(svc.db, d["deployment_id"], at)) == 2
