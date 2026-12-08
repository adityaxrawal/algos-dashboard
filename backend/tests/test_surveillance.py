"""M26.4 — stocks on the exchange surveillance lists (ASM/GSM/ESM/SMS): new entries refused with SURVEILLANCE_LIST
(exits always allowed); backtest universes drop them on dates on/after the snapshot that listed them."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from algo_dashboard.db import Database
from algo_dashboard.execution.risk import RiskLimits, RiskManager
from algo_dashboard.services.margins import (
    SurveillanceUniverse,
    surveillance_on,
    surveillance_snapshots,
)
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    Position,
    ProductType,
    Segment,
    Side,
)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "algo.db")
    with d.transaction() as conn:
        conn.executemany("INSERT INTO surveillance VALUES (?, ?, ?, ?, ?, ?, ?)", [
            ("2026-12-01", "NSE", "ASM", "OLDASM", "INE000000009", "LTASM - I (13)", "Old"),
            ("2026-12-08", "NSE", "ASM", "A2ZINFRA", "INE619I01012", "LTASM - I (13)", "A2Z"),
            ("2026-12-08", "NSE", "GSM", "AGSTRA", "INE583L01014", "GSM 0", "AGS"),
            ("2026-12-08", "BSE", "GSM", "500059", "INE071A01013", "0", "BIL VYAPAR"),  # BSE code: matched to NSE by ISIN
            ("2026-12-08", "BSE", "SMS", "MOHITIND", "", "", "Mohit"),                 # no ISIN: matched by symbol
        ])
        conn.execute("INSERT INTO equity_leverage VALUES ('2026-12-08', 'BILVYAPAR', 'INE071A01013', '1', NULL, NULL)")
    return d


def test_listed_symbols_per_snapshot_map_bse_codes_to_nse_symbols_by_isin(db):
    listed = surveillance_on(db, date(2026, 12, 8))
    assert set(listed) == {"A2ZINFRA", "AGSTRA", "BILVYAPAR", "MOHITIND"}
    assert "NSE ASM" in listed["A2ZINFRA"] and "BSE GSM" in listed["BILVYAPAR"]
    assert set(surveillance_on(db, date(2026, 12, 5))) == {"OLDASM"}
    assert surveillance_on(db, date(2026, 11, 30)) == {}
    assert [d for d, _ in surveillance_snapshots(db, until=date(2026, 12, 31))] == [date(2026, 12, 1), date(2026, 12, 8)]


def test_universe_drops_listed_symbols_only_from_the_snapshot_date(db):
    snaps = surveillance_snapshots(db, until=date(2026, 12, 31))
    u = SurveillanceUniverse(None, ["A2ZINFRA", "OLDASM", "RELIANCE"], snaps)
    assert u.members_at(date(2026, 11, 2)) == ["A2ZINFRA", "OLDASM", "RELIANCE"]  # no history before the first import
    assert u.members_at(date(2026, 12, 2)) == ["A2ZINFRA", "RELIANCE"]
    assert u.members_at(date(2026, 12, 9)) == ["OLDASM", "RELIANCE"]  # OLDASM left the list in the 12-08 snapshot


def _risk(listed):
    r = RiskManager(limits=RiskLimits(), clock=None)
    r.surveillance_loader = lambda day: listed
    return r


INST = Instrument("1", "A2ZINFRA", Segment.NSE_EQ, "EQUITY", lot_size=1)
NOW = datetime(2026, 12, 8, 10, 0)


def test_risk_refuses_a_new_entry_in_a_listed_stock():
    r = _risk({"A2ZINFRA": "NSE ASM LTASM - I (13)"})
    why = r.approve(OrderIntent("A2ZINFRA", Side.BUY, 10, OrderType.MARKET, product=ProductType.INTRADAY), 1e6, 1e6, {},
                    ref_price=50.0, now=NOW, instrument=INST)
    assert why is not None and why.startswith("SURVEILLANCE_LIST") and "NSE ASM" in why


def test_risk_always_lets_an_exit_through():
    r = _risk({"A2ZINFRA": "NSE ASM LTASM - I (13)"})
    held = {"A2ZINFRA": Position("A2ZINFRA", quantity=10, avg_price=50.0)}
    assert r.approve(OrderIntent("A2ZINFRA", Side.SELL, 10, OrderType.MARKET, product=ProductType.INTRADAY), 1e6, 1e6, held,
                     ref_price=50.0, now=NOW, instrument=INST) is None


def test_unlisted_stock_is_not_affected():
    r = _risk({"OTHER": "NSE GSM 0"})
    assert r.approve(OrderIntent("A2ZINFRA", Side.BUY, 10, OrderType.MARKET, product=ProductType.INTRADAY), 1e6, 1e6, {},
                     ref_price=50.0, now=NOW, instrument=INST) is None


def test_dhan_master_flags_any_non_n_value(tmp_path):
    from algo_dashboard.services.margins import master_surveillance_flags

    (tmp_path / "instruments").mkdir()
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "SECURITY_ID,UNDERLYING_SYMBOL,INSTRUMENT,ASM_GSM_FLAG,ASM_GSM_CATEGORY\n"
        "1,DIGJAMLMTD,EQUITY,Y,\n2,TGL,EQUITY,R,\n3,RELIANCE,EQUITY,N,\n")
    assert master_surveillance_flags(tmp_path) == {"DIGJAMLMTD": "Dhan master ASM/GSM flag Y", "TGL": "Dhan master ASM/GSM flag R"}
    assert master_surveillance_flags(tmp_path / "nowhere") == {}


def test_backtest_universe_is_wrapped_only_when_a_snapshot_falls_inside_the_run(tmp_path):
    from algo_dashboard.services import backtest as bt

    d = Database(tmp_path / "algo.db")
    with d.transaction() as conn:
        conn.execute("INSERT INTO surveillance VALUES ('2026-12-08', 'NSE', 'ASM', 'A2ZINFRA', 'INE619I01012', 'I', 'A2Z')")
    data = {"A2ZINFRA": None, "RELIANCE": None}
    assert bt.build_universe({"to": "2026-11-30"}, data, tmp_path) is None  # run ends before the first snapshot: unchanged
    u = bt.build_universe({"to": "2026-12-31"}, data, tmp_path)
    assert u.members_at(date(2026, 12, 7)) == ["A2ZINFRA", "RELIANCE"] and u.members_at(date(2026, 12, 8)) == ["RELIANCE"]


def test_a_refused_entry_shows_its_reason_in_the_order_journal(tmp_path):
    from datetime import timedelta

    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.execution.feed import FakeQuoteFeed
    from algo_dashboard.execution.journal import TradeJournal
    from algo_dashboard.execution.notify import Notifier
    from algo_dashboard.execution.paper import PaperBroker
    from algo_dashboard.execution.runner import LoopConfig, TradingLoop
    from algo_dashboard.strategies.base import Strategy

    class BuyOnce(Strategy):
        name = "buy-once"
        done = False

        def on_bar(self, ctx):
            if self.done:
                return []
            self.done = True
            return [OrderIntent("A2ZINFRA", Side.BUY, 5, OrderType.MARKET, tag="t", reason="entry")]

    state = {"t": datetime(2026, 12, 8, 9, 25)}

    def clock():
        cur = state["t"]
        state["t"] = cur + timedelta(minutes=5)
        return cur

    risk = RiskManager(limits=RiskLimits())
    risk.surveillance_loader = lambda day: {"A2ZINFRA": "NSE ASM LTASM - I (13)"}
    journal = TradeJournal(tmp_path / "journal")
    TradingLoop(strategy=BuyOnce(), broker=PaperBroker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0)),
                feed=FakeQuoteFeed({"A2ZINFRA": 50.0}), instruments={"A2ZINFRA": INST},
                config=LoopConfig(strategy_name="s", mode="paper", max_iterations=3, poll_seconds=0),
                cost_model=CostModel(slippage_pct=0.0), starting_capital=50_000, risk=risk, journal=journal,
                notifier=Notifier(), clock=clock).run()
    orders = journal.orders()
    assert len(orders) == 1 and orders.iloc[0]["status"] == "rejected"
    assert str(orders.iloc[0]["reason"]).startswith("SURVEILLANCE_LIST")


def test_the_worker_loader_merges_the_sheet_and_the_dhan_master(db, tmp_path):
    from algo_dashboard.execution.paper_worker import PaperWorker

    (tmp_path / "instruments").mkdir(exist_ok=True)
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text("UNDERLYING_SYMBOL,ASM_GSM_FLAG\nDIGJAMLMTD,Y\n")
    dep = {"deployment_id": "d", "strategy_id": "x", "mode": "paper", "params": {}, "instrument_ids": [], "capital": "1000",
           "session": {}, "risk": {}}
    load = PaperWorker(dep, db=db, feed=None, journal_root=tmp_path / "j")._surveillance_loader()
    got = load(date(2026, 12, 8))
    assert {"DIGJAMLMTD", "A2ZINFRA", "BILVYAPAR"} <= set(got)
