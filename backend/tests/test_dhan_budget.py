"""M32.2 — the shared, cross-process Dhan budget (data/state/dhan_budget.db): one token bucket per category for every
process, background lanes capped below the total so interactive calls keep a reserve, per-IST-day allotments that
survive restarts, and a 429 anywhere starts a cooldown every process honours. Orders stay on the in-process limiter."""

from __future__ import annotations

import multiprocessing as mp
import time
from datetime import date

import pytest

from algo_dashboard.data.dhan_budget import BudgetExhausted, DhanBudget


class Clock:
    def __init__(self, t: float = 1_000.0, day: date = date(2026, 12, 9)) -> None:
        self.t, self.day, self.slept = t, day, []

    def now(self) -> float:
        return self.t

    def today(self) -> str:
        return self.day.isoformat()

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def _budget(tmp_path, clock, **kw):
    return DhanBudget(tmp_path / "state" / "dhan_budget.db", now=clock.now, today=clock.today, sleep=clock.sleep, **kw)


def test_the_total_rate_is_shared_and_background_lanes_are_capped(tmp_path):
    c = Clock()
    b = _budget(tmp_path, c)
    for _ in range(10):
        b.acquire("data", "interactive")
    assert c.t - 1_000.0 == pytest.approx(9 / 4.5, abs=0.05)  # burst of 1, then 4.5 req/s
    c2 = Clock()
    bg = _budget(tmp_path / "x", c2)
    for _ in range(10):
        bg.acquire("data", "sync")
    assert c2.t - 1_000.0 == pytest.approx(9 / 3.0, abs=0.05)  # background lanes at ≤ 3 req/s


def test_daily_allotments_per_lane_and_the_total(tmp_path):
    c = Clock()
    b = _budget(tmp_path, c, allotments={"sync": 3, "bulk": 2})
    for _ in range(3):
        b.acquire("data", "sync")
    with pytest.raises(BudgetExhausted) as e:
        b.acquire("data", "sync")
    assert e.value.lane == "sync"
    b.acquire("data", "bulk")
    b.acquire("data", "bulk")
    with pytest.raises(BudgetExhausted):
        b.acquire("data", "bulk")
    b.acquire("data", "interactive")  # interactive is only bound by the day's total
    assert b.usage() == {"sync": 3, "bulk": 2, "interactive": 1}
    c.day = date(2026, 12, 10)
    b.acquire("data", "sync")  # a new IST day starts from zero
    assert b.usage()["sync"] == 1


def test_counts_survive_a_restart(tmp_path):
    c = Clock()
    _budget(tmp_path, c).acquire("data", "bulk")
    assert _budget(tmp_path, c).usage()["bulk"] == 1


def test_a_429_in_one_process_holds_every_process(tmp_path):
    c = Clock()
    a, other = _budget(tmp_path, c), _budget(tmp_path, c)
    a.rate_limited("data", seconds=30, reason="DH-904 on /charts/intraday")
    assert other.state()["cooldown_until"] == pytest.approx(1_030.0)
    other.acquire("data", "interactive")
    assert c.t >= 1_030.0 and sum(c.slept) >= 30.0


def test_categories_have_their_own_rates_and_no_daily_cap(tmp_path):
    c = Clock()
    b = _budget(tmp_path, c, allotments={"interactive": 1})
    for _ in range(3):
        b.acquire("marketfeed", "interactive")
    assert c.t - 1_000.0 == pytest.approx(2 / 0.9, abs=0.05)
    with pytest.raises(ValueError):
        b.acquire("orders", "interactive")  # orders never go through the shared budget


def _hammer(path: str, n: int, q) -> None:
    b = DhanBudget(path)
    out = []
    for _ in range(n):
        b.acquire("data", "interactive")
        out.append(time.time())
    q.put(out)


def test_three_processes_together_never_exceed_the_rate(tmp_path):
    path = str(tmp_path / "state" / "dhan_budget.db")
    DhanBudget(path)  # create the schema once
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    procs = [ctx.Process(target=_hammer, args=(path, 6, q)) for _ in range(3)]
    for p in procs:
        p.start()
    stamps = sorted(t for _ in procs for t in q.get(timeout=60))
    for p in procs:
        p.join(timeout=30)
    assert len(stamps) == 18
    worst = max(sum(1 for t in stamps if s <= t < s + 1.0) for s in stamps)
    assert worst <= 5  # 1 burst + 4.5 req/s: Dhan's 5 req/s is never exceeded in any one-second window


def test_the_limiter_delegates_data_categories_and_keeps_orders_in_process(tmp_path, monkeypatch):
    from algo_dashboard.data import dhan_budget
    from algo_dashboard.data.rate_limiter import DhanRateLimiter

    calls = []

    class Spy:
        def acquire(self, category, lane):
            calls.append((category, lane))

    monkeypatch.setattr(dhan_budget, "_PROCESS", {"budget": Spy(), "lane": "bulk"})
    lim = DhanRateLimiter()
    lim.acquire("data")
    lim.acquire("optionchain")
    lim.acquire("orders")
    assert calls == [("data", "bulk"), ("optionchain", "bulk")]
    with dhan_budget.lane("sync"):
        lim.acquire("data")
    assert calls[-1] == ("data", "sync")


def test_only_a_process_talking_to_dhan_itself_is_budgeted(tmp_path):
    from types import SimpleNamespace

    from algo_dashboard.data import dhan_budget

    try:
        assert dhan_budget.configure_for(SimpleNamespace(api_base="http://127.0.0.1:9999/v2", data_dir=tmp_path), "bulk") is None
        assert dhan_budget.current()[0] is None
        b = dhan_budget.configure_for(SimpleNamespace(api_base="https://api.dhan.co/v2", data_dir=tmp_path), "bulk")
        assert b is not None and b.path == tmp_path / "state" / "dhan_budget.db" and dhan_budget.current() == (b, "bulk")
    finally:
        dhan_budget.reset()
