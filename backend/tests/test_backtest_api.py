"""M4: backtest API (BT-*), strategy registry (STR-*), cost settings (SET-*)."""

from __future__ import annotations

import socket
import threading
import time

import pandas as pd
import pytest
import requests
import uvicorn

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.services import broker as broker_svc


class _LocalUvicorn:
    def __init__(self, app) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            self.port = int(s.getsockname()[1])
        cfg = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            try:
                if requests.get(f"{self.base_url}/api/v1/health", timeout=0.5).status_code == 200:
                    return self
            except requests.RequestException:
                pass
            time.sleep(0.05)
        raise RuntimeError("uvicorn did not start")

    def __exit__(self, *_exc) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)


# ---- a test-local strategy (fixture code, not shipped strategy code) -------


from pydantic import BaseModel, Field

from algo_dashboard.strategies import Strategy, registry
from algo_dashboard.types import OrderIntent, ProductType, Side


class ApiFlipParams(BaseModel):
    entry_close: float = Field(102.0, description="Buy when close >= this")
    exit_close: float = Field(105.0, description="Sell when close >= this")
    qty: int = Field(10, gt=0, description="Units per trade")


class ApiFlipStrategy(Strategy):
    name = "api-flip"
    version = "1.0.0"
    summary = "One-shot flip: buy at/above entry_close, sell at/above exit_close."
    params_model = ApiFlipParams

    def __init__(self, entry_close: float = 102.0, exit_close: float = 105.0, qty: int = 10) -> None:
        self.entry_close = float(entry_close)
        self.exit_close = float(exit_close)
        self.qty = int(qty)
        self._entered = False
        self._holding = False

    def on_bar(self, ctx) -> list[OrderIntent]:
        sym = next(iter(ctx.history))
        close = float(ctx.history[sym]["close"].iloc[-1])
        if not self._entered and close >= self.entry_close:
            self._entered = True
            self._holding = True
            return [OrderIntent(symbol=sym, side=Side.BUY, quantity=self.qty, product=ProductType.CNC, tag="flip-entry")]
        if self._holding and close >= self.exit_close:
            self._holding = False
            return [OrderIntent(symbol=sym, side=Side.SELL, quantity=self.qty, product=ProductType.CNC, tag="flip-exit")]
        return []


def _plant_bars(data_dir, symbol: str = "GOLD", n: int = 10) -> None:
    """Deterministic daily bars: open_k = prev close, close_k = 100 + k."""
    idx = pd.bdate_range("2025-02-03", periods=n, tz="UTC")
    closes = [100.0 + k for k in range(n)]
    opens = [100.0] + closes[:-1]
    df = pd.DataFrame(
        {
            "open": opens,
            "high": [max(o, c) + 1 for o, c in zip(opens, closes)],
            "low": [min(o, c) - 1 for o, c in zip(opens, closes)],
            "close": closes,
            "volume": [1000.0] * n,
        },
        index=idx,
    )
    df.index.name = "timestamp"
    out = data_dir / "daily"
    out.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out / f"{symbol}.parquet")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DHAN_CLIENT_ID", "1000000001")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "fake-jwt-token")
    monkeypatch.delenv("ALGO_API_TOKEN", raising=False)
    import algo_dashboard.api as api_mod

    monkeypatch.setattr(api_mod, "_JOBS", None)
    broker_svc.invalidate_cache()
    yield tmp_path
    registry.unregister("api-flip")
    broker_svc.invalidate_cache()
    monkeypatch.setattr(api_mod, "_JOBS", None)


def _body(**over) -> dict:
    body = {
        "strategy_id": "api-flip",
        "symbols": [{"symbol": "GOLD", "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": "99"}],
        "timeframe": "daily",
        "from": "2025-02-03",
        "to": "2025-02-14",
        "initial_capital": "100000",
        "slippage_bps": 0,
        "params": {"entry_close": 102, "exit_close": 105, "qty": 10},
    }
    body.update(over)
    return body


def _poll(base: str, job_id: str, timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = requests.get(f"{base}/api/v1/system/jobs/{job_id}", timeout=5)
        assert res.status_code == 200, res.text
        body = res.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.1)
    raise AssertionError("backtest job did not finish")


def test_backtest_api_full_lifecycle_and_determinism(env):
    import algo_dashboard.api as api_mod

    _plant_bars(env / "data")
    registry.unregister("api-flip")
    registry.register("api-flip", ApiFlipStrategy)
    ZERO = {f: 0.0 for f in CostModel.__dataclass_fields__}

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url

        # STR-01 sees the registered strategy; STR-03 returns its JSON schema
        strats = requests.get(f"{base}/api/v1/strategies", timeout=10).json()
        assert "api-flip" in [s["strategy_id"] for s in strats["items"]]
        schema = requests.get(f"{base}/api/v1/strategies/api-flip/schema", timeout=10).json()
        assert "qty" in schema["schema"]["properties"]
        assert schema["schema"]["properties"]["entry_close"]["default"] == 102.0
        assert schema["defaults"]["entry_close"] == 102.0

        # BT-01 -> 202 with run/job ids + queue position
        res = requests.post(f"{base}/api/v1/backtests", json=_body(cost_overrides=ZERO), timeout=10)
        assert res.status_code == 202, res.text
        created = res.json()
        run_id, job_id = created["run_id"], created["job_id"]
        assert created["queue_position"] >= 0
        assert run_id.startswith("bt-")

        job = _poll(base, job_id)
        assert job["status"] == "completed", job
        assert job["result"]["run_id"] == run_id
        # reproducibility: all three hashes stored
        assert len(job["result"]["config_hash"]) == 64
        assert job["result"]["code_git_hash"]
        assert len(job["result"]["data_version_hash"]) == 64

        # BT-03: stored input config + hashes
        detail = requests.get(f"{base}/api/v1/backtests/{run_id}", timeout=10).json()
        assert detail["config"]["strategy_id"] == "api-flip"
        assert detail["config"]["initial_capital"] == "100000"
        assert detail["config_hash"] and detail["code_git_hash"] and detail["data_version_hash"]

        # BT-02 list contains it
        lst = requests.get(f"{base}/api/v1/backtests", timeout=10).json()
        assert run_id in [r["run_id"] for r in lst["items"]]
        assert set(lst) == {"items", "next_cursor", "has_more"}

        # BT-04/05/06/07 artifacts
        trades = requests.get(f"{base}/api/v1/backtests/{run_id}/trades", timeout=10).json()
        assert trades["items"], trades
        equity = requests.get(f"{base}/api/v1/backtests/{run_id}/equity", timeout=10).json()
        assert equity["items"] and equity["items"][-1]["equity"] == pytest.approx(100030.0)
        metrics = requests.get(f"{base}/api/v1/backtests/{run_id}/metrics", timeout=10).json()
        assert "by_year" in metrics["breakdowns"] and metrics["breakdowns"]["by_year"] == {"2025": 30.0}
        csv = requests.get(f"{base}/api/v1/backtests/{run_id}/export?what=trades", timeout=10)
        assert csv.status_code == 200 and "text/csv" in csv.headers["content-type"]
        assert "net_pnl" in csv.text

        # determinism: identical request → byte-identical artifacts
        res2 = requests.post(f"{base}/api/v1/backtests", json=_body(cost_overrides=ZERO), timeout=10)
        assert res2.status_code == 202
        job2 = _poll(base, res2.json()["job_id"])
        assert job2["status"] == "completed", job2
        run2 = job2["result"]["run_id"]
        t1 = requests.get(f"{base}/api/v1/backtests/{run_id}/export?what=trades", timeout=10).text
        t2 = requests.get(f"{base}/api/v1/backtests/{run2}/export?what=trades", timeout=10).text
        e1 = requests.get(f"{base}/api/v1/backtests/{run_id}/export?what=equity", timeout=10).text
        e2 = requests.get(f"{base}/api/v1/backtests/{run2}/export?what=equity", timeout=10).text
        assert t1 == t2 and e1 == e2
        d2 = requests.get(f"{base}/api/v1/backtests/{run2}", timeout=10).json()
        assert d2["config_hash"] == detail["config_hash"]
        assert d2["data_version_hash"] == detail["data_version_hash"]

        # BT-09 compare
        cmp_res = requests.get(f"{base}/api/v1/backtests/compare?ids={run_id},{run2}", timeout=10)
        assert cmp_res.status_code == 200
        assert len(cmp_res.json()["items"]) == 2

        # BT-08 clone with an override -> new run with the changed param
        clone = requests.post(
            f"{base}/api/v1/backtests/{run_id}/clone",
            json={"params": {"entry_close": 106, "exit_close": 108, "qty": 5}},
            timeout=10,
        )
        assert clone.status_code == 202, clone.text
        cjob = _poll(base, clone.json()["job_id"])
        assert cjob["status"] == "completed", cjob
        cdetail = requests.get(f"{base}/api/v1/backtests/{clone.json()['run_id']}", timeout=10).json()
        assert cdetail["config"]["params"]["entry_close"] == 106
        assert cdetail["config_hash"] != detail["config_hash"]

        # BT-10 delete -> 404 afterwards
        assert requests.delete(f"{base}/api/v1/backtests/{run_id}", timeout=10).status_code == 204
        assert requests.get(f"{base}/api/v1/backtests/{run_id}", timeout=10).status_code == 404
        assert requests.get(f"{base}/api/v1/backtests/{run_id}/trades", timeout=10).status_code == 404


def test_backtest_rejects_unknown_strategy_and_invalid_bodies(env):
    import algo_dashboard.api as api_mod

    _plant_bars(env / "data")
    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url
        # no strategies registered at all -> 412 before anything queues
        r = requests.post(f"{base}/api/v1/backtests", json=_body(), timeout=10)
        assert r.status_code == 412
        assert r.json()["error"]["code"] == "PRECONDITION_FAILED"

        registry.register("api-flip", ApiFlipStrategy)
        try:
            # unknown strategy id
            r = requests.post(f"{base}/api/v1/backtests", json=_body(strategy_id="nope"), timeout=10)
            assert r.status_code == 412
            # bad timeframe
            r = requests.post(f"{base}/api/v1/backtests", json=_body(timeframe="2m"), timeout=10)
            assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_PARAMS"
            # from > to
            r = requests.post(
                f"{base}/api/v1/backtests", json=_body(**{"from": "2025-03-01", "to": "2025-02-01"}), timeout=10
            )
            assert r.status_code == 400
            # missing body fields -> 422 INVALID_PARAMS envelope
            r = requests.post(f"{base}/api/v1/backtests", json={}, timeout=10)
            assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_PARAMS"
            # no bars in range -> job fails with 412-class precondition
            r = requests.post(f"{base}/api/v1/backtests", json=_body(**{"from": "2020-01-01", "to": "2020-02-01"}), timeout=10)
            assert r.status_code == 202
            job = _poll(base, r.json()["job_id"])
            assert job["status"] == "failed"
            assert "No bars" in (job["error"] or "")
        finally:
            registry.unregister("api-flip")


def test_strategies_registry_empty_shape_and_404(env):
    import algo_dashboard.api as api_mod

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url
        # every shipped plugin is discovered on app start (reference-sma since M6, more from M20)
        lst = requests.get(f"{base}/api/v1/strategies", timeout=10).json()
        assert set(lst) == {"items", "next_cursor", "has_more"}
        listed = [s["strategy_id"] for s in lst["items"]]
        registry.discover()
        assert "reference-sma" in listed and set(listed) == set(registry.ids())
        nf = requests.get(f"{base}/api/v1/strategies/ghost", timeout=10)
        assert nf.status_code == 404
        assert nf.json()["error"]["code"] == "NOT_FOUND"


def test_cost_model_settings_roundtrip(env):
    import algo_dashboard.api as api_mod

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url

        get0 = requests.get(f"{base}/api/v1/settings/cost-model", timeout=10)
        assert get0.status_code == 200
        cm = get0.json()
        assert cm["defaults"]["stt_delivery_pct"] == 0.001
        assert cm["overrides"] == {}
        assert "futures" in cm["segments"]

        # SET-04: update one segment's field
        put = requests.put(
            f"{base}/api/v1/settings/cost-model/futures",
            json={"fields": {"stt_futures_sell_pct": 0.0007}},
            timeout=10,
        )
        assert put.status_code == 200, put.text
        assert put.json()["overrides"]["stt_futures_sell_pct"] == 0.0007
        assert put.json()["effective"]["stt_futures_sell_pct"] == 0.0007

        # invalid field for the segment / bad value -> 400
        r = requests.put(
            f"{base}/api/v1/settings/cost-model/futures",
            json={"fields": {"stt_delivery_pct": 0.002}},
            timeout=10,
        )
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_PARAMS"
        r = requests.put(
            f"{base}/api/v1/settings/cost-model/futures",
            json={"fields": {"stt_futures_sell_pct": -1}},
            timeout=10,
        )
        assert r.status_code == 400
        r = requests.put(f"{base}/api/v1/settings/cost-model/nope", json={"fields": {}}, timeout=10)
        assert r.status_code == 400

        # SET-05: reset the segment back to defaults
        dele = requests.delete(f"{base}/api/v1/settings/cost-model/futures", timeout=10)
        assert dele.status_code == 200
        assert dele.json()["overrides"] == {}
        assert dele.json()["effective"]["stt_futures_sell_pct"] == 0.0005
