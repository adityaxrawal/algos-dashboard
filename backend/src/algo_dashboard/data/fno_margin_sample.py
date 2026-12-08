"""M26.5: F&O margin rates sampled from Dhan's margin calculator, stored as dated snapshots.

`algod margin-sample` (run by the owner on a trading day, OPS-3) asks Dhan's `/margincalculator` for one lot of the
near-month future and the naked at-the-money short CE and PE, each as NRML (`MARGIN`) and MIS (`INTRADAY`), and
`/margincalculator/multi` for hedged structures (iron fly, iron condor, put credit spread) built from the option chain.
The result goes to `data/reference/margins/fno/<IST date>.json`.

Rates (owner decisions 2026-12-09):
- futures: margin / (future LTP x lot), per product;
- short options: margin / (spot x lot) of the naked ATM short, the HIGHER of CE and PE, per product — the engine's
  `short_option_margin_pct` is a share of the underlying's value;
- hedged structures are report-only: Dhan's basket margin next to the engine's strike-gap figure for the same legs.

Backtests, gates and paper deployments resolve per underlying: an explicit run value > the latest sample > Settings
(`resolve_margin_rates`); the resolved rates are recorded in the run's `fno.margin_rates`, so a reproduction reuses them.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PRODUCTS = ("MARGIN", "INTRADAY")  # Dhan productType: MARGIN = NRML (carry forward), INTRADAY = MIS
DEFAULT_WINGS = (2, 3, 4, 6, 8)
DEFAULT_DELTAS = (0.15, 0.20, 0.25)
SAME_TOLERANCE = 0.005  # MIS "equals" NRML when within 0.5 % of it


def sample_dir(data_dir: Path | str) -> Path:
    return Path(data_dir) / "reference" / "margins" / "fno"


def _product(product: Any) -> str:
    v = str(getattr(product, "value", product) or "").upper()
    return "INTRADAY" if v == "INTRADAY" else "MARGIN"


@dataclass(frozen=True)
class FnoMarginRates:
    """Per-underlying rates by product. futures: share of contract notional; short_option: share of the underlying's
    value for a naked short. Underlyings without an entry use the defaults (the run's / Settings' single values)."""

    futures: dict[str, dict[str, float]] = field(default_factory=dict)
    short_option: dict[str, dict[str, float]] = field(default_factory=dict)
    default_futures: float = 0.12
    default_short_option: float = 0.15

    def future(self, underlying: str, product: Any = "MARGIN") -> float:
        by = self.futures.get(str(underlying).upper()) or {}
        return float(by.get(_product(product), by.get("MARGIN", self.default_futures)))

    def short(self, underlying: str, product: Any = "MARGIN") -> float:
        by = self.short_option.get(str(underlying).upper()) or {}
        return float(by.get(_product(product), by.get("MARGIN", self.default_short_option)))

    @classmethod
    def from_fno(cls, fno: dict[str, Any]) -> FnoMarginRates:
        rec = (fno or {}).get("margin_rates") or {}
        return cls(futures={k.upper(): {p: float(x) for p, x in v.items()} for k, v in (rec.get("futures") or {}).items()},
                   short_option={k.upper(): {p: float(x) for p, x in v.items()} for k, v in (rec.get("short_option") or {}).items()},
                   default_futures=float((fno or {}).get("futures_margin_pct") or 0.12),
                   default_short_option=float((fno or {}).get("short_option_margin_pct") or 0.15))


# ---- sampling ---------------------------------------------------------------------------------------------------------

def _step(strikes: list[float]) -> float:
    gaps = sorted({round(b - a, 6) for a, b in pairwise(strikes) if b > a})
    return gaps[0] if gaps else 0.0


def _engine_hedged(legs: list[dict[str, Any]], naked_per_unit: float, lot: int) -> float:
    """The backtest engine's margin for the same legs: each short covered by a long of its type pays min(strike gap,
    naked); an uncovered short pays naked (`BacktestEngine._short_option_unit_margin`)."""
    total = 0.0
    for s in (x for x in legs if x["side"] == "SELL"):
        longs = [x for x in legs if x["side"] == "BUY" and x["type"] == s["type"]]
        width = max((abs(x["strike"] - s["strike"]) for x in longs), default=None)
        total += (naked_per_unit if width is None else min(width, naked_per_unit)) * lot
    return total


def _by_delta(chain: dict[float, dict], typ: str, target: float, spot: float) -> float | None:
    """Out-of-the-money strike of `typ` whose |delta| is nearest `target` (ties: further out). None without deltas."""
    cands = []
    for k, row in chain.items():
        leg = row.get(typ) or {}
        d = leg.get("delta")
        if d is None or (typ == "CE" and k < spot) or (typ == "PE" and k > spot):
            continue
        cands.append((abs(abs(float(d)) - target), -abs(k - spot), k))
    return min(cands)[2] if cands else None


def _structures(chain: dict[float, dict], spot: float, atm: float, step: float, wings: Iterable[int],
                deltas: Iterable[float]) -> list[dict[str, Any]]:
    """Leg specs (type, strike, side), BUY legs first, or a `skipped` reason when a strike is not in the chain."""
    out: list[dict[str, Any]] = []

    def build(name: str, w: int, shorts: list[tuple[str, float | None]], delta: float | None = None) -> None:
        item: dict[str, Any] = {"structure": name, "wing_steps": w}
        if delta is not None:
            item["short_delta"] = delta
        if any(k is None for _, k in shorts):
            out.append({**item, "legs": [], "skipped": "no option deltas in Dhan's chain"})
            return
        longs = [(t, k + w * step if t == "CE" else k - w * step) for t, k in shorts]
        legs = [{"type": t, "strike": float(k), "side": "BUY"} for t, k in longs] + \
               [{"type": t, "strike": float(k), "side": "SELL"} for t, k in shorts]
        missing = [f"{leg['type']} {leg['strike']:g}" for leg in legs if leg["type"] not in (chain.get(leg["strike"]) or {})]
        out.append({**item, "legs": legs, **({"skipped": f"not in Dhan's chain: {', '.join(missing)}"} if missing else {})})

    for w in wings:
        build("iron_fly", w, [("CE", atm), ("PE", atm)])
    for d in deltas:
        ce, pe = _by_delta(chain, "CE", d, spot), _by_delta(chain, "PE", d, spot)
        for w in wings:
            build("iron_condor", w, [("CE", ce), ("PE", pe)], d)
            build("put_spread", w, [("PE", pe)], d)
    return out


def sample_underlying(client: Any, *, underlying: str, index_security_id: str, lot_size: int, future_security_id: str,
                      future_expiry: date, today: date, wings: Iterable[int] = DEFAULT_WINGS,
                      deltas: Iterable[float] = DEFAULT_DELTAS) -> dict[str, Any]:
    """One underlying's sample (see the module docstring). `client` is a DhanClient (or a stand-in in tests)."""
    expiries = sorted(e for e in client.option_chain_expiries(index_security_id, "IDX_I") if e >= today.isoformat())
    if not expiries:
        raise ValueError(f"{underlying}: Dhan lists no option expiry on or after {today}")
    chain_raw = client.option_chain(index_security_id, "IDX_I", expiries[0])
    spot, chain = float(chain_raw.get("spot") or 0), chain_raw.get("strikes") or {}
    if spot <= 0 or not chain:
        raise ValueError(f"{underlying}: Dhan's option chain for {expiries[0]} has no spot or no strikes")
    strikes = sorted(float(k) for k in chain)
    step, atm = _step(strikes), min(strikes, key=lambda k: (abs(k - spot), k))
    lot = int(lot_size)

    def margin(sid: str, side: str, product: str, price: float) -> float:
        return float(client.margin_calculator(security_id=sid, exchange_segment="NSE_FNO", transaction_type=side, quantity=lot,
                                              product_type=product, price=float(price)).totalMargin)

    fut_ltp = float(client.ltp_price(future_security_id, "NSE_FNO") or 0)
    if fut_ltp <= 0:
        raise ValueError(f"{underlying}: no last price for the future {future_security_id}")
    fut = {p: margin(future_security_id, "BUY", p, fut_ltp) for p in PRODUCTS}
    naked: dict[str, dict[str, Any]] = {}
    for typ in ("CE", "PE"):
        leg = chain[atm].get(typ) or {}
        if not leg.get("security_id"):
            raise ValueError(f"{underlying}: no ATM {typ} at {atm:g} in Dhan's chain")
        m = {p: margin(leg["security_id"], "SELL", p, float(leg.get("last_price") or 0)) for p in PRODUCTS}
        naked[typ] = {**{p: m[p] / (spot * lot) for p in PRODUCTS}, "margin": m, "security_id": leg["security_id"],
                      "ltp": leg.get("last_price")}
    rates = {"futures": {p: fut[p] / (fut_ltp * lot) for p in PRODUCTS},
             "short_option": {p: max(naked["CE"][p], naked["PE"][p]) for p in PRODUCTS}}

    hedged = []
    for spec in _structures(chain, spot, atm, step, wings, deltas):
        for p in PRODUCTS:
            row = {**spec, "product": p}
            if not spec.get("skipped"):
                legs = [{**leg, "security_id": chain[leg["strike"]][leg["type"]]["security_id"],
                         "ltp": chain[leg["strike"]][leg["type"]].get("last_price")} for leg in spec["legs"]]
                scrips = [{"securityId": leg["security_id"], "exchangeSegment": "NSE_FNO", "transactionType": leg["side"],
                           "quantity": lot, "productType": p, "price": float(leg["ltp"] or 0), "triggerPrice": 0.0} for leg in legs]
                dhan = float(client.margin_calculator_multi(scrips, include_position=False))
                eng = _engine_hedged(legs, rates["short_option"][p] * spot, lot)
                row.update(legs=legs, dhan_margin=dhan, engine_margin=eng, ratio=(dhan / eng) if eng else None)
            hedged.append(row)

    def same(kind: str) -> bool:
        a, b = rates[kind]["MARGIN"], rates[kind]["INTRADAY"]
        return abs(a - b) <= SAME_TOLERANCE * a

    return {"underlying": underlying, "expiry": expiries[0], "spot": spot, "atm_strike": atm, "strike_step": step, "lot_size": lot,
            "future": {"security_id": future_security_id, "expiry": future_expiry.isoformat(), "ltp": fut_ltp, "margin": fut},
            "naked": naked, "rates": rates, "mis_equals_nrml": {k: same(k) for k in ("futures", "short_option")}, "hedged": hedged}


def run_margin_sample(client: Any, master: Any, data_dir: Path | str, today: date, underlyings: Iterable[str], *,
                      index_ids: dict[str, str], sampled_at: str, in_session: bool, wings: Iterable[int] = DEFAULT_WINGS,
                      deltas: Iterable[float] = DEFAULT_DELTAS) -> tuple[Path, dict[str, Any]]:
    """Sample every underlying (near-month future from the prepared Dhan F&O master) and write the dated snapshot."""
    body: dict[str, Any] = {"sampled_at": sampled_at, "in_session": in_session,
                            "source": "Dhan /margincalculator (1 lot) + /margincalculator/multi (no open positions)", "underlyings": {}}
    for u in underlyings:
        ul = str(u).upper()
        futs = master[(master["underlying_symbol"] == ul) & master["instrument"].str.startswith("FUT") & (master["expiry"] >= today)]
        if futs.empty:
            raise ValueError(f"{ul}: no unexpired future in the cached Dhan F&O master (re-sync instruments in F3)")
        f = futs.sort_values("expiry").iloc[0]
        body["underlyings"][ul] = sample_underlying(
            client, underlying=ul, index_security_id=index_ids[ul], lot_size=int(f["lot_size"]),
            future_security_id=str(int(f["security_id"])), future_expiry=f["expiry"], today=today, wings=wings, deltas=deltas)
    return write_sample(data_dir, today, body), body


def summary_lines(body: dict[str, Any]) -> list[str]:
    """Human-readable summary printed by `algod margin-sample`."""
    out = [] if body.get("in_session") else ["note: sampled outside market hours - prices are the last traded ones"]
    for ul, s in body["underlyings"].items():
        r, same = s["rates"], s["mis_equals_nrml"]
        out.append(f"{ul}: spot {s['spot']:,.2f}, lot {s['lot_size']}, expiry {s['expiry']}, ATM {s['atm_strike']:g}")
        out.append(f"  futures       NRML {_pct(r['futures']['MARGIN'])}  MIS {_pct(r['futures']['INTRADAY'])}"
                   f"  ({'MIS = NRML' if same['futures'] else 'MIS differs'})")
        out.append(f"  naked short   NRML {_pct(r['short_option']['MARGIN'])}  MIS {_pct(r['short_option']['INTRADAY'])} of spot"
                   f"  (CE {_pct(s['naked']['CE']['MARGIN'])}, PE {_pct(s['naked']['PE']['MARGIN'])} NRML;"
                   f" {'MIS = NRML' if same['short_option'] else 'MIS differs'})")
        for h in s["hedged"]:
            name = f"{h['structure']} wings {h['wing_steps']}" + (f" |delta| {h['short_delta']}" if "short_delta" in h else "")
            if h.get("skipped"):
                out.append(f"  {name:<34} {h['product']:<8} skipped: {h['skipped']}")
            else:
                ratio = "-" if h["ratio"] is None else f"{h['ratio']:.2f}x"
                out.append(f"  {name:<34} {h['product']:<8} Dhan {h['dhan_margin']:>12,.0f}  engine {h['engine_margin']:>12,.0f}  {ratio}")
    return out


# ---- storage ----------------------------------------------------------------------------------------------------------

def write_sample(data_dir: Path | str, day: date, body: dict[str, Any]) -> Path:
    folder = sample_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day.isoformat()}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({**body, "date": day.isoformat()}, indent=2, default=str))
    os.replace(tmp, path)
    return path


def latest_sample(data_dir: Path | str) -> dict[str, Any] | None:
    """The newest dated sample, or None. Files not named `<YYYY-MM-DD>.json` are ignored."""
    folder = sample_dir(data_dir)
    if not folder.exists():
        return None
    days = []
    for p in folder.glob("*.json"):
        try:
            days.append((date.fromisoformat(p.stem), p))
        except ValueError:
            continue
    for day, p in sorted(days, reverse=True):
        try:
            body = json.loads(p.read_text())
        except (OSError, ValueError):
            logger.warning("F&O margin sample %s is unreadable; using an older one", p)
            continue
        body["date"] = day.isoformat()
        return body
    return None


# ---- resolution -------------------------------------------------------------------------------------------------------

def resolve_margin_rates(fno: dict[str, Any], defaults: dict[str, Any], data_dir: Path | str | None) -> dict[str, Any]:
    """`fno` with `margin_rates` per underlying: an explicit run value > the latest Dhan sample > Settings. Call BEFORE
    the Settings values are filled in (an unset field is None). A block that already has `margin_rates` is returned
    unchanged (a reproduction keeps its recorded rates)."""
    if not fno or fno.get("margin_rates"):
        return fno
    sample = latest_sample(data_dir) if data_dir is not None else None
    sampled = (sample or {}).get("underlyings") or {}
    fut_req, opt_req = fno.get("futures_margin_pct"), fno.get("short_option_margin_pct")
    fut_set, opt_set = float(defaults.get("futures_margin_pct", 0.12)), float(defaults.get("short_option_margin_pct", 0.15))
    futures, short, source = {}, {}, {}
    for u in fno.get("underlyings") or []:
        ul = str(u["symbol"]).upper()
        got = (sampled.get(ul) or {}).get("rates") or {}
        src = f"dhan sample {sample['date']}" if got else "settings"
        futures[ul] = {p: float(fut_req) for p in PRODUCTS} if fut_req is not None else \
            {p: float(got["futures"][p]) for p in PRODUCTS} if got else {p: fut_set for p in PRODUCTS}
        short[ul] = {p: float(opt_req) for p in PRODUCTS} if opt_req is not None else \
            {p: float(got["short_option"][p]) for p in PRODUCTS} if got else {p: opt_set for p in PRODUCTS}
        if fut_req is not None or opt_req is not None:
            src = "request" if (fut_req is not None and opt_req is not None) else f"request + {src}"
        source[ul] = src
    return {**fno, "margin_rates": {"source": source, "sample_date": (sample or {}).get("date") if sampled else None,
                                    "futures": futures, "short_option": short}}


def _pct(x: float) -> str:
    return f"{100 * x:.2f} %"


def margin_rates_warning(fno: dict[str, Any]) -> str | None:
    """The run warning that says where each underlying's F&O margin rates came from."""
    rec = (fno or {}).get("margin_rates")
    if not rec:
        return None
    parts, need_sample = [], False
    for ul, src in rec["source"].items():
        f, o = rec["futures"][ul], rec["short_option"][ul]
        label = "Dhan sample " + src.split("dhan sample ", 1)[1] if src.startswith("dhan sample") else \
            "Settings" if src == "settings" else src.replace("dhan sample", "Dhan sample").replace("settings", "Settings")
        need_sample |= "settings" in src
        parts.append(f"{ul}: {label} (futures NRML {_pct(f['MARGIN'])} / MIS {_pct(f['INTRADAY'])}; naked short option "
                     f"NRML {_pct(o['MARGIN'])} / MIS {_pct(o['INTRADAY'])} of the underlying)")
    hint = " - no Dhan sample for some underlyings: run `algod margin-sample` on a trading day" if need_sample else ""
    return "F&O margins: " + "; ".join(parts) + hint
