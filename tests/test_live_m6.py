"""M6 acceptance: live start gates (a negative test per gate), kill-switch layers + mid-order fault injection,
reconciliation, promotion gate, token-expiry pause, and the reference plugin in a live dry-run (fake Dhan)."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
import test_backtest_api as _api
from test_deployments import NullStrategy

from algo_dashboard.data.dhan_client import DhanClient
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import broker as broker_svc
from algo_dashboard.services import live, promotion, reconciliation
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.strategies import registry
from algo_dashboard.testing import FakeDhanServer

env = _api.env
IID = "NSE_EQ|HDFCBANK|EQUITY|1333|||"


def _broker_pos(qty: int) -> dict:
    return {"securityId": "1333", "tradingSymbol": "HDFCBANK", "exchangeSegment": "NSE_EQ", "productType": "INTRADAY",
            "positionType": "LONG", "netQty": qty, "buyAvg": 100.0, "sellAvg": 0.0, "costPrice": 100.0,
            "realizedProfit": 0.0, "unrealizedProfit": 0.0}


def _working_order(oid: str = "1") -> dict:
    return {"dhanClientId": "1000000001", "orderId": oid, "exchangeOrderId": f"1100{oid}", "correlationId": f"c{oid}",
            "orderStatus": "PENDING", "transactionType": "BUY", "exchangeSegment": "NSE_EQ", "productType": "INTRADAY",
            "orderType": "LIMIT", "validity": "DAY", "tradingSymbol": "HDFCBANK", "securityId": "1333", "quantity": 1,
            "disclosedQuantity": 0, "price": 90.0, "triggerPrice": 0.0, "afterMarketOrder": False, "remainingQuantity": 1,
            "filledQty": 0, "averageTradedPrice": 0.0, "omsErrorCode": "", "omsErrorDescription": "", "algoId": "0",
            "createTime": "2026-12-01 10:00:00", "updateTime": "2026-12-01 10:00:00"}


class LiveWorkerStub:
    """Factory product for gate tests: records calls, no real loop."""

    def __init__(self, d, calls):
        self.d, self.calls, self._alive = d, calls, False
        self.auth_failed = False

    def preflight(self):
        return [{"id": "feed", "passed": True, "detail": "ok"}]

    def start(self):
        self._alive = True
        self.calls.append("start")

    def pause(self):
        self.calls.append("pause")

    def resume(self):
        self.calls.append("resume")

    def stop(self, square_off=True):
        self._alive = False

    def alive(self):
        return self._alive

    def kill(self):
        self.calls.append("kill")

    def release_kill(self):
        self.calls.append("release_kill")


@pytest.fixture()
def stack(env, monkeypatch):
    """Fake Dhan + a service wired for live; every gate starts GREEN and each test breaks exactly one."""
    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    srv = FakeDhanServer().start()
    srv.state.token_validity = "31/12/2030 23:59"
    srv.state.available_balance = 5_000_000.0
    monkeypatch.setattr(broker_svc, "DhanClient", lambda cid, tok, base: DhanClient(cid, tok, srv.v2_url))
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    monkeypatch.setattr("algo_dashboard.ops.preflight.default_public_ip_resolver", lambda *a, **k: "127.0.0.1")
    monkeypatch.setattr(live, "_market_open", lambda: (True, "market open"))
    db = Database(env / "data" / "algo.db")
    calls: list = []
    svc = DeploymentService(db, lambda d: LiveWorkerStub(d, calls), heartbeat_s=60, snapshot_every_s=3600)
    svc.put_limits({"max_daily_loss": "10000", "max_open_positions": 2})
    # promotion gate green: 20 qualifying paper sessions + approved review
    for i in range(20):
        day = datetime(2026, 10, 1, 4, 0, tzinfo=timezone.utc) + timedelta(days=i)
        promotion.record_heartbeat(db, strategy_id="null-strat", deployment_id=f"p{i}", now=day)
        promotion.record_heartbeat(db, strategy_id="null-strat", deployment_id=f"p{i}", now=day + timedelta(hours=3))
    promotion.submit_review(db, "null-strat", "approve", "tester", "20 clean sessions reviewed by hand")
    reconciliation.reconcile(db, [], [])
    yield svc, srv, db, calls
    svc.shutdown()
    srv.stop()
    registry.unregister("null-strat")


def _live_dep(svc, **over):
    body = {"strategy_id": "null-strat", "mode": "live", "params": {"qty": 1}, "instrument_ids": [IID], "capital": "100000"}
    body.update(over)
    return svc.create(body)["deployment_id"]


def _confirm_and_start(svc, did):
    tok = svc.issue_confirmation(did, "null-strat LIVE")["confirm_token"]
    return svc.start(did, confirm_token=tok)


def _failed_ids(exc: AppError) -> set[str]:
    return {c["id"] for c in (exc.details or {}).get("checks", []) if c["blocking"] and not c["passed"]}


# ---- baseline: everything green -> confirmation -> start -> audit -------------------------------


def test_live_start_happy_path_is_audited_and_token_is_single_use(stack):
    svc, _srv, db, calls = stack
    did = _live_dep(svc)
    pf = svc.preflight(did)
    assert pf["ready"], [c for c in pf["checks"] if not c["passed"]]
    assert {c["id"] for c in pf["checks"]} >= {"live_enabled", "token", "static_ip", "funds", "risk_limits", "market_open",
                                               "kill_switch", "reconciled", "promotion", "size_cap"}
    tok = svc.issue_confirmation(did, "null-strat LIVE")["confirm_token"]
    assert svc.start(did, confirm_token=tok)["state"] == "running" and "start" in calls
    with db.connection() as conn:
        acts = [r["action"] for r in conn.execute("SELECT action FROM audit_log")]
    assert "live.confirmation" in acts and "live.start_authorised" in acts
    # the token is burned: a second deployment cannot reuse it
    did2 = _live_dep(svc, strategy_id="null-strat")
    svc.stop(did)
    with pytest.raises(AppError) as e:
        svc.start(did2, confirm_token=tok)
    assert e.value.error_code == "PRECONDITION_FAILED"


# ---- negative test per gate ---------------------------------------------------------------------


def test_gate_live_flag_disabled(stack, monkeypatch):
    svc, *_ = stack
    did = _live_dep(svc)
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    with pytest.raises(AppError) as e:
        svc.start(did, confirm_token="x")
    assert e.value.error_code == "FORBIDDEN" and e.value.http_status == 403
    with pytest.raises(AppError) as e2:
        _live_dep(svc)  # creating a live deployment is blocked too
    assert e2.value.error_code == "PRECONDITION_FAILED"


def test_gate_confirm_token_missing_wrong_phrase_stale_reused(stack):
    svc, _srv, db, _ = stack
    did = _live_dep(svc)
    with pytest.raises(AppError) as e:
        svc.start(did)
    assert e.value.error_code == "PRECONDITION_FAILED" and "confirm_token" in e.value.message
    with pytest.raises(AppError) as e:
        svc.issue_confirmation(did, "yes")
    assert e.value.error_code == "INVALID_PARAMS"
    # stale token (> 60 s)
    tok = svc.issue_confirmation(did, "null-strat LIVE")["confirm_token"]
    with db.transaction() as conn:
        conn.execute("UPDATE live_confirmations SET expires_at = '2000-01-01T00:00:00.000000Z'")
    with pytest.raises(AppError) as e:
        svc.start(did, confirm_token=tok)
    assert e.value.error_code == "PRECONDITION_FAILED"
    # a token for another deployment is not accepted
    other = _live_dep(svc)
    tok2 = svc.issue_confirmation(other, "null-strat LIVE")["confirm_token"]
    with pytest.raises(AppError):
        svc.start(did, confirm_token=tok2)
    assert svc.get(did)["state"] == "created"  # no state change on a refused start


@pytest.mark.parametrize(
    ("break_it", "failed_check"),
    [
        ("ip", "static_ip"),
        ("dhan_ks", "dhan_kill_switch"),
        ("funds", "funds"),
        ("token", "token"),
        ("limits", "risk_limits"),
        ("market", "market_open"),
        ("promotion", "promotion"),
        ("recon", "reconciled"),
    ],
)
def test_gate_preflight_each_check_blocks_start(stack, monkeypatch, break_it, failed_check):
    svc, srv, db, _ = stack
    did = _live_dep(svc)
    tok = svc.issue_confirmation(did, "null-strat LIVE")["confirm_token"]  # green at issue time, then break one thing
    if break_it == "ip":
        srv.state.primary_ip = "203.0.113.9"
    elif break_it == "dhan_ks":
        srv.state.kill_switch_status = "ACTIVE"
    elif break_it == "funds":
        srv.state.available_balance = 10.0
    elif break_it == "token":
        srv.state.token_validity = "01/12/2026 00:01"
    elif break_it == "limits":
        svc.put_limits({"max_daily_loss": None})
    elif break_it == "market":
        monkeypatch.setattr(live, "_market_open", lambda: (False, "market closed"))
    elif break_it == "promotion":
        promotion.submit_review(db, "null-strat", "reject", "tester", "regression found in the sessions")
    elif break_it == "recon":
        srv.state.positions[("NSE_EQ", "1333")] = _broker_pos(7)
    with pytest.raises(AppError) as e:
        svc.start(did, confirm_token=tok)
    assert e.value.error_code == "PRECONDITION_FAILED" and failed_check in _failed_ids(e.value), (break_it, e.value.message)
    assert svc.get(did)["state"] == "created"
    # and the confirmation is only offered on a clean pre-flight
    with pytest.raises(AppError) as e2:
        svc.issue_confirmation(did, "null-strat LIVE")
    assert e2.value.error_code == "PRECONDITION_FAILED"


def test_gate_platform_kill_switch_blocks_live_start(stack):
    svc, *_ = stack
    did = _live_dep(svc)
    tok = svc.issue_confirmation(did, "null-strat LIVE")["confirm_token"]
    svc.engage_kill_switch("drill")
    with pytest.raises(AppError) as e:
        svc.start(did, confirm_token=tok)
    assert e.value.error_code == "PRECONDITION_FAILED" and "kill switch" in e.value.message


# ---- promotion gate -----------------------------------------------------------------------------


def test_promotion_requires_sessions_before_approval_and_counts_only_clean_long_days(tmp_path):
    db = Database(tmp_path / "algo.db")
    base = datetime(2026, 11, 2, 4, 0, tzinfo=timezone.utc)
    for i in range(19):
        promotion.record_heartbeat(db, strategy_id="s", deployment_id="d", now=base + timedelta(days=i))
        promotion.record_heartbeat(db, strategy_id="s", deployment_id="d", now=base + timedelta(days=i, hours=3))
    promotion.record_heartbeat(db, strategy_id="s", deployment_id="short", now=base + timedelta(days=40))  # < 2h: no
    promotion.record_heartbeat(db, strategy_id="s", deployment_id="bad", now=base + timedelta(days=41))
    promotion.record_heartbeat(db, strategy_id="s", deployment_id="bad", now=base + timedelta(days=41, hours=4), errored=True)
    assert promotion.qualifying_sessions(db, "s") == 19
    with pytest.raises(AppError) as e:
        promotion.submit_review(db, "s", "approve", "me", "looks fine to me, honestly")
    assert e.value.error_code == "PRECONDITION_FAILED"
    with pytest.raises(AppError):
        promotion.submit_review(db, "s", "approve", "me", "short")  # notes too short
    promotion.record_heartbeat(db, strategy_id="s", deployment_id="d20", now=base + timedelta(days=50))
    promotion.record_heartbeat(db, strategy_id="s", deployment_id="d20", now=base + timedelta(days=50, hours=3))
    assert promotion.gate_status(db, "s")["passed"] is False  # 20 sessions but no review yet
    assert promotion.submit_review(db, "s", "approve", "me", "20 sessions reviewed one by one")["passed"] is True
    assert promotion.submit_review(db, "s", "reject", "me", "drawdown profile unacceptable")["passed"] is False


# ---- reconciliation ------------------------------------------------------------------------------


def test_reconciliation_mismatch_blocks_until_acknowledged_and_new_diff_invalidates_ack(stack):
    _svc, srv, db, _ = stack
    srv.state.positions[("NSE_EQ", "1333")] = _broker_pos(7)
    c = broker_svc.live_client()
    st = reconciliation.reconcile(db, c.positions(), c.order_list())
    assert st["status"] == "mismatch" and st["diffs"][0]["delta"] == 7
    assert reconciliation.is_clear(db)[0] is False
    # the API layer requires actor + note; the service acknowledges the *current* diff set
    reconciliation.acknowledge(db, "operator", "pre-existing manual position, accepted")
    assert reconciliation.is_clear(db)[0] is True
    srv.state.positions[("NSE_EQ", "1333")]["netQty"] = 9  # the diff changed -> ack no longer applies
    st = reconciliation.reconcile(db, c.positions(), c.order_list())
    assert st["status"] == "mismatch"


def test_reconciliation_stale_state_blocks(stack):
    _svc, _srv, db, _ = stack
    from algo_dashboard.services.kv import kv_get, kv_put

    s, _ = kv_get(db, "live_reconciliation")
    s["checked_at"] = "2000-01-01T00:00:00Z"
    kv_put(db, "live_reconciliation", s)
    ok, why = reconciliation.is_clear(db)
    assert not ok and "old" in why


def test_unknown_open_broker_orders_cannot_be_acknowledged(stack):
    _svc, srv, db, _ = stack
    srv.state.orders["9"] = _working_order("9")
    c = broker_svc.live_client()
    st = reconciliation.reconcile(db, c.positions(), c.order_list())
    assert st["status"] == "mismatch" and st["unknown_open_orders"]
    with pytest.raises(AppError) as e:
        reconciliation.acknowledge(db, "me", "ignoring it for now ok")
    assert e.value.error_code == "CONFLICT"


# ---- kill switch layers ---------------------------------------------------------------------------


def test_kill_layers_2_and_3_need_kill_confirmation_and_release_needs_clean_reconciliation(stack):
    svc, srv, db, _ = stack
    with pytest.raises(AppError) as e:
        svc.engage_kill_switch("drill", layers=(1, 2))
    assert e.value.error_code == "INVALID_PARAMS"
    srv.state.orders["1"] = _working_order("1")
    state = svc.engage_kill_switch("emergency", layers=(1, 2), confirm="KILL")
    assert state["engaged"]
    assert srv.state.orders["1"]["orderStatus"] in ("CANCELLED", "CANCELED")  # layer 2 cancelled the working order
    with db.connection() as conn:
        layers = sorted({r["layer"] for r in conn.execute("SELECT layer FROM kill_switch_events")})
    assert layers == [1, 2]
    # layer 3 (account kill switch) activates only when flat
    state = svc.engage_kill_switch("hard stop", layers=(1, 3), confirm="KILL")
    assert srv.state.kill_switch_status == "ACTIVE"
    # releasing with live exposure context needs the typed word and a clean reconciliation
    with pytest.raises(AppError) as e:
        svc.release_kill_switch("all clear")
    assert e.value.error_code == "INVALID_PARAMS"
    srv.state.positions[("NSE_EQ", "1333")] = _broker_pos(3)
    with pytest.raises(AppError) as e:
        svc.release_kill_switch("all clear", confirm="RELEASE")
    assert e.value.error_code == "PRECONDITION_FAILED"
    srv.state.positions.clear()
    assert svc.release_kill_switch("all clear", confirm="RELEASE")["engaged"] is False
    assert srv.state.kill_switch_status == "INACTIVE"  # layer 3 was deactivated on release


# ---- token expiry mid-session: pause, never retry-loop ----------------------------------------------


def test_broker_auth_failure_pauses_deployment_and_resume_is_gated(stack):
    import threading

    svc, srv, _db, _calls = stack
    did = _live_dep(svc)
    _confirm_and_start(svc, did)
    svc._workers[did].auth_failed = True  # the loop sets this when Dhan answers 401 (loop level covered elsewhere)
    svc._halt = threading.Event()
    svc._heartbeat_s = 0.05
    th = threading.Thread(target=svc._monitor, args=(did,), daemon=True)
    th.start()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and svc.get(did)["state"] != "paused":
        time.sleep(0.05)
    svc._halt.set()
    th.join(timeout=2)
    d = svc.get(did)
    assert d["state"] == "paused" and "auth failed" in (d["error"] or ""), d
    # resume re-runs the live gates: an expired token blocks it
    srv.state.token_validity = "01/12/2026 00:01"
    with pytest.raises(AppError) as e:
        svc.start(did)
    assert "token" in _failed_ids(e.value)


# ---- real LiveWorker + DhanBroker against the fake Dhan -----------------------------------------------


def _seed_hdfc(db):
    with db.transaction() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(instruments)")]
        row = {"instrument_id": IID, "symbol": "HDFCBANK", "name": "HDFC Bank", "segment": "NSE_EQ", "instrument_type": "EQUITY",
               "security_id": "1333", "lot_size": 1, "tick_size": 0.05, "margin_pct": 1.0, "kind": "equity",
               "synced_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z"}
        row = {k: v for k, v in row.items() if k in cols}
        conn.execute(f"INSERT OR REPLACE INTO instruments ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))


def _session_clock():
    import pandas as pd

    return pd.Timestamp("2026-12-01 11:00", tz="Asia/Kolkata")


def _buy(qty=1):
    from algo_dashboard.types import OrderIntent, OrderType, ProductType, Side

    return OrderIntent(symbol="HDFCBANK", side=Side.BUY, quantity=qty, order_type=OrderType.MARKET, product=ProductType.INTRADAY, tag="t")


def test_kill_switch_engaged_mid_order_halts_the_order_path(stack, tmp_path):
    """Fault injection: a slow broker ack is in flight when the kill switch is engaged. The engage waits for the
    single order writer, the next order is rejected by the risk gate *before* any broker call, the position is
    flattened, and the event lands in RSK-05 and the audit log."""
    import threading

    from algo_dashboard.execution.live_worker import LiveWorker

    svc, srv, db, _ = stack
    _seed_hdfc(db)
    svc._factory = lambda d: LiveWorker(d, db=db, client=broker_svc.live_client(), journal_root=tmp_path / "j",
                                        poll_seconds=0.05, clock=_session_clock)
    did = _live_dep(svc, instrument_ids=[IID])
    _confirm_and_start(svc, did)
    worker = svc._workers[did]
    loop = worker._loop
    time.sleep(0.4)  # let the loop poll a price
    assert loop.prices.get("HDFCBANK")
    srv.state.faults.place_order_delay_s = 0.6
    done = threading.Event()

    def first_order():
        with loop._state_lock:  # the single order-writer section
            loop._execute(_buy(), _session_clock())
        done.set()

    t = threading.Thread(target=first_order)
    t.start()
    time.sleep(0.2)  # the first order is now waiting on the slow ack
    t0 = time.monotonic()
    svc.engage_kill_switch("fault injection")  # blocks on the order writer, then kills
    waited = time.monotonic() - t0
    t.join(timeout=5)
    assert done.is_set() and waited >= 0.2  # engage did not interleave with the in-flight order
    srv.state.faults.place_order_delay_s = 0.0

    sent_before = len(srv.state.orders)
    with loop._state_lock:
        loop._execute(_buy(), _session_clock())  # second entry after the kill
    assert len(srv.state.orders) == sent_before, "an entry reached the broker after the kill switch"
    assert loop.risk.kill_switch is True
    # the first order filled, then kill() flattened it with a reducing order
    sides = [o["transactionType"] for o in srv.state.orders.values()]
    assert sides.count("BUY") == 1 and sides.count("SELL") == 1
    assert sum(int(p["netQty"]) for p in srv.state.positions.values()) == 0
    # evidence
    ev = svc.risk_events(type_="kill_switch")[0]
    assert ev[0]["action"] == "engage" and ev[0]["reason"] == "fault injection"
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'risk.kill_switch.engage'").fetchone()["n"] == 1
    assert svc.get(did)["state"] == "paused"


def test_reference_plugin_in_live_dry_run_against_fake_dhan(stack, tmp_path):
    """Quality bar #6 (live-dry-run): the same plugin, driven bar by bar through DhanBroker -> fake Dhan."""
    import pandas as pd

    from algo_dashboard.execution.dhan_live import DhanBroker
    from algo_dashboard.execution.feed import Quote
    from algo_dashboard.execution.journal import TradeJournal
    from algo_dashboard.execution.runner import LoopConfig, TradingLoop
    from algo_dashboard.strategies.reference_sma import ReferenceSma
    from algo_dashboard.types import Instrument, Segment

    _svc, srv, _db, _ = stack
    inst = {"HDFCBANK": Instrument(security_id="1333", symbol="HDFCBANK", segment=Segment.NSE_EQ, instrument_type="EQUITY")}
    closes = [10, 10, 10, 9, 8, 12, 14, 13, 9, 8, 8, 8]  # golden series: cross up at bar 5, down at bar 8

    class Scripted:
        def __init__(self):
            self.i = 0

        def fetch(self, symbols):
            return {"HDFCBANK": Quote(symbol="HDFCBANK", ltp=float(closes[min(self.i, len(closes) - 1)]), volume=1.0)}

        def history(self, *a, **k):
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

        daily_history = history

    feed = Scripted()
    broker = DhanBroker.from_dhan_client(broker_svc.live_client(), instruments=inst)
    loop = TradingLoop(
        ReferenceSma(fast=2, slow=3, qty=5), broker, feed, inst,
        config=LoopConfig(strategy_name="dry", mode="live", bar_interval_min=5, poll_seconds=0.01),
        journal=TradeJournal(tmp_path / "j"), starting_capital=1_000_000.0,
    )
    base = pd.Timestamp("2026-12-01 10:00", tz="Asia/Kolkata")
    loop.warmup()
    for k in range(len(closes) + 1):
        feed.i = k
        loop._clock = lambda k=k: base + pd.Timedelta(minutes=5 * k)
        loop.run_once(base + pd.Timedelta(minutes=5 * k))
    orders = list(srv.state.orders.values())
    assert [o["transactionType"] for o in orders] == ["BUY", "SELL"], [o["transactionType"] for o in orders]
    assert all(o["orderStatus"] == "TRADED" for o in orders) and all(int(o["quantity"]) == 5 for o in orders)
    assert sum(int(p["netQty"]) for p in srv.state.positions.values()) == 0
    assert loop.portfolio.positions["HDFCBANK"].quantity == 0
