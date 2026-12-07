"""F&O leg-group structure analytics: payoff at expiry, max profit/loss, breakevens, and net Greeks."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from ..backtest.options_model import bs_greeks, implied_vol
from ..data.fno_reference import parse_contract_symbol

RATE = 0.065  # annual risk-free rate for Black-Scholes (≈ 91-day T-bill)
ASSUMED_IV = 0.15  # used only for a leg whose LTP gives no implied vol (no quote, below intrinsic, at expiry)


def _dec(v: float | Decimal) -> str:
    return f"{Decimal(str(v)):.2f}"


def parse_option_symbol(symbol: str) -> dict[str, Any] | None:
    """Leg fields from a platform contract symbol (`NIFTY-29DEC2026-24000-CE`, `NIFTY-FUT-29DEC2026`).

    Delegates to `fno_reference.parse_contract_symbol`, the one parser for the symbols the platform writes; a
    future comes back with `strike=None` (a linear leg). `None` for anything else (e.g. a cash-equity hedge)."""
    p = parse_contract_symbol(symbol.strip().upper())
    if p is None:
        return None
    return {"underlying": p["underlying"], "expiry": p["expiry"].isoformat(), "strike": p["strike"], "option_type": p["option_type"]}


def _payoff_at_spot(legs: list[dict[str, Any]], spot: float) -> float:
    total = 0.0
    for leg in legs:
        strike = leg.get("strike")
        opt = leg.get("option_type")
        qty = int(leg["qty"])
        avg = float(leg["avg_price"])
        if strike is None or not opt:
            total += qty * (spot - avg)
        elif opt == "CE":
            total += qty * (max(spot - strike, 0.0) - avg)
        else:
            total += qty * (max(strike - spot, 0.0) - avg)
    return total


def _payoff_summary(legs: list[dict[str, Any]]) -> tuple[float | None, float | None, list[float]]:
    strikes = sorted({float(l["strike"]) for l in legs if l.get("strike") is not None})
    if not strikes:
        return None, None, []
    hi = strikes[-1] * 2.0 + 100.0
    pts = [0.0, *strikes, hi]
    vals = [_payoff_at_spot(legs, s) for s in pts]

    # Check if unbounded on right (slope > 0 or < 0 beyond max strike)
    right_slope = _payoff_at_spot(legs, hi + 100.0) - vals[-1]
    max_profit: float | None = max(vals) if right_slope <= 1e-6 else None
    min_val = min(vals)
    max_loss: float | None = max(0.0, -min_val) if right_slope >= -1e-6 else None

    breakevens: list[float] = []
    for i in range(len(pts) - 1):
        y1, y2 = vals[i], vals[i + 1]
        if y1 == 0.0 and pts[i] > 0:
            breakevens.append(round(pts[i], 2))
        elif (y1 < 0 < y2) or (y1 > 0 > y2):
            t = -y1 / (y2 - y1)
            breakevens.append(round(pts[i] + t * (pts[i + 1] - pts[i]), 2))
    return max_profit, max_loss, breakevens


def build_structures(positions: list[dict[str, Any]], today_ist: date) -> list[dict[str, Any]]:
    """Group open positions with a `leg_group_id` into F&O structures with payoff, max loss, and Greeks."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for p in positions:
        gid = p.get("leg_group_id")
        if gid:
            groups.setdefault(str(gid), []).append(p)

    out: list[dict[str, Any]] = []
    for gid, raw_legs in groups.items():
        legs: list[dict[str, Any]] = []
        spot: float | None = None
        expiries: list[str] = []
        net_credit = 0.0
        entry_val = 0.0
        cur_val = 0.0
        unrealized = 0.0
        has_ltp = True
        greeks = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}

        for r in raw_legs:
            parsed = parse_option_symbol(r["symbol"]) or {}
            qty = int(r["qty"])
            avg = float(r["avg_price"])
            ltp = float(r["ltp"]) if r.get("ltp") is not None else None
            if r.get("spot") is not None:
                spot = float(r["spot"])
            if parsed.get("expiry"):
                expiries.append(parsed["expiry"])
            net_credit += -qty * avg
            entry_val += qty * avg
            if ltp is not None:
                cur_val += qty * ltp
                unrealized += qty * (ltp - avg)
            else:
                has_ltp = False
            legs.append({
                "symbol": r["symbol"],
                "side": "SELL" if qty < 0 else "BUY",
                "qty": qty,
                "avg_price": f"{avg:.4f}",
                "ltp": f"{ltp:.4f}" if ltp is not None else None,
                "ltp_ts": r.get("ltp_ts"),
                "unrealized": _dec(qty * (ltp - avg)) if ltp is not None else None,
                "strike": parsed.get("strike"),
                "option_type": parsed.get("option_type"),
                "expiry": parsed.get("expiry"),
                "underlying": parsed.get("underlying"),
                "iv_pct": None,
                "iv_source": None,
            })

        expiry = min(expiries) if expiries else None
        dte = max(0, (date.fromisoformat(expiry) - today_ist).days) if expiry else None
        t_years = max((dte or 0) / 365.25, 1e-6)
        sources: set[str] = set()
        if spot and spot > 0:
            for leg in legs:
                if leg["strike"] is not None and leg["option_type"]:
                    k, opt = float(leg["strike"]), str(leg["option_type"])
                    ltp = float(leg["ltp"]) if leg["ltp"] is not None else None
                    iv = implied_vol(ltp, spot, k, t_years, RATE, opt) if ltp is not None else None
                    leg["iv_source"] = "implied" if iv is not None else "assumed"
                    sigma = iv if iv is not None else ASSUMED_IV
                    leg["iv_pct"] = round(sigma * 100, 2)
                    sources.add(leg["iv_source"])
                    g = bs_greeks(spot, k, t_years, RATE, sigma, opt)
                    q = int(leg["qty"])
                    greeks["delta"] += q * g["delta"]
                    greeks["gamma"] += q * g["gamma"]
                    greeks["theta"] += q * g["theta_day"]
                    greeks["vega"] += q * g["vega_1pct"]
                elif leg["underlying"]:  # a future: delta one per unit, no gamma/theta/vega
                    greeks["delta"] += int(leg["qty"])

        max_profit, max_loss, breakevens = _payoff_summary(legs)
        out.append({
            "group_id": gid,
            "underlying": next((l["underlying"] for l in legs if l.get("underlying")), None),
            "expiry": expiry,
            "dte": dte,
            "spot": _dec(spot) if spot is not None else None,
            "net_credit": _dec(net_credit),
            "entry_value": _dec(entry_val),
            "current_value": _dec(cur_val) if has_ltp else None,
            "unrealized": _dec(unrealized) if has_ltp else None,
            "max_profit": _dec(max_profit) if max_profit is not None else None,
            "max_loss": _dec(max_loss) if max_loss is not None else None,
            "breakevens": breakevens,
            "greeks": {k: round(v, 4) for k, v in greeks.items()},
            # "implied": every option leg's sigma solved from its LTP; "assumed": none could be (15% used); "mixed": some
            "greeks_basis": (sources.pop() if len(sources) == 1 else "mixed") if sources else None,
            "legs": legs,
        })
    return out
