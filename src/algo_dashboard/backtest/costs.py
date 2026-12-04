"""Indian market transaction cost model (Dhan schedule, Decimal precision).

Rates mirror the DhanHQ schedule and post-April 1, 2026 Union Budget STT
schedules.

VERIFICATION STATUS (2026-12-01): **PARTIALLY VERIFIED**.

VERIFIED against Dhan's published pricing page (https://dhan.co/pricing, read 2026-12-01; calculator
https://dhan.co/calculators/brokerage-calculator.md last updated 2026-11-12):
  brokerage (delivery ₹0; intraday/MTF min(₹20, 0.03%); F&O ₹20 per executed order), STT equity
  (delivery 0.1% buy+sell, intraday 0.025% sell), NSE equity transaction charge 0.0030699%, SEBI 0.0001%,
  stamp duty (delivery 0.015% buy, intraday 0.003% buy), IPFT 0.0000001%, GST 18%, DP charge ₹12.50 + GST.
  Dhan also charges 0.10% brokerage on derivative contracts that go to physical delivery and ₹20 on
  expired/exercised/assigned options — NOT modelled. Index contracts held into expiry are cash-settled at intrinsic
  value against NSE's official close (`settlement_cost_decimal`: exercise STT only, M19 QS-STR-07).

UNVERIFIED (primary source unreadable from the build environment on 2026-12-01 — NSE PDFs timed out):
  - F&O exchange transaction charges: futures 0.00183 %, options 0.03553 % on premium (from 1 Mar 2026). ADOPTED on the
    owner's decision (2026-12-01) from two secondary summaries of NSE circular FA73061 (27 Feb 2026); the circular
    itself was unreadable. The pre-2026 values were 0.00173 % / 0.03503 %.
  - STT futures 0.05% sell / options 0.15% sell (Finance Act 2026, NSE circular FATAX73524, effective
    1 Apr 2026): consistent across news summaries, primary text not read.
  - Stamp duty on F&O buys (0.002% futures, 0.003% options).
Verify these against the NSE circulars and a real contract note (`POST /api/reports/reconcile` compares
modelled vs actual charges), then update this paragraph with the source and date.

- Brokerage: Equity delivery ₹0; Equity intraday min(₹20, 0.03%); F&O flat ₹20/order.
- STT: Delivery 0.1% buy & sell; Intraday eq 0.025% sell; Futures 0.05% sell;
       Options 0.15% sell (on premium).
- NSE Txn: Equity 0.0030699%; Futures 0.00183% and Options 0.03553% (UNVERIFIED, see above).
- SEBI: 0.0001% (₹10/Cr); Stamp (buy only): 0.015% CNC, 0.003% MIS/OPT, 0.002% FUT.
- GST: 18% on brokerage + exchange txn + SEBI + IPFT + DP charge.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Any

import pandas as pd

from ..types import ProductType, Segment

_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")
_Q6 = Decimal("0.000001")


def _d(val: float | str | Decimal) -> Decimal:
    return val if isinstance(val, Decimal) else Decimal(str(val))


def _q(val: Decimal, quant: Decimal) -> Decimal:
    return val.quantize(quant, rounding=ROUND_HALF_UP)


@dataclass
class CostModel:
    # Brokerage (Dhan)
    brokerage_cap_intraday: float = 20.0
    brokerage_intraday_pct: float = 0.0003
    brokerage_fno_flat: float = 20.0

    # Statutory (effective April 1, 2026)
    stt_intraday_sell_pct: float = 0.00025   # 0.025% on sell (equity intraday)
    stt_delivery_pct: float = 0.001          # 0.1% buy & sell (delivery)
    stt_futures_sell_pct: float = 0.0005     # 0.05% on sell (futures, Budget 2026)
    stt_options_sell_pct: float = 0.0015     # 0.15% on sell of premium (options, Budget 2026)
    # STT on an exercised (in-the-money, held long into expiry) option: % of its intrinsic (settlement) value, paid by
    # the buyer. 0.15 % per QS-STR-07 (owner spec 2026-12-03, Budget 2026 rate; primary circular UNVERIFIED like the
    # other F&O STT rates). Assigned sellers and expired OTM options pay none.
    stt_options_exercise_pct: float = 0.0015

    txn_nse_equity_pct: float = 0.000030699  # 0.0030699% (₹3.07/lakh) — Dhan pricing page, verified 2026-12-01
    txn_nse_futures_pct: float = 0.0000183   # 0.00183% (₹1.83/lakh) — secondary sources, NSE FA73061 from 1 Mar 2026; UNVERIFIED
    txn_nse_options_pct: float = 0.0003553   # 0.03553% on premium — secondary sources, NSE FA73061 from 1 Mar 2026; UNVERIFIED

    sebi_turnover_pct: float = 0.000001      # 0.0001% (₹10/Cr)
    ipft_pct: float = 0.000000001            # 0.0000001%

    stamp_intraday_buy_pct: float = 0.00003  # 0.003% on buy
    stamp_delivery_buy_pct: float = 0.00015  # 0.015% on buy
    stamp_deriv_buy_pct: float = 0.00002     # 0.002% on buy
    stamp_options_buy_pct: float = 0.00003   # 0.003% on buy (options)

    dp_charge_delivery_sell: float = 12.5    # DP charge per delivery SELL instruction (before 18% GST) — Dhan pricing page, 2026-12-01
    gst_pct: float = 0.18                    # 18% on brokerage + txn + sebi + ipft + dp_charge

    # Slippage: fraction of price per side (set per-strategy via engine config)
    slippage_pct: float = 0.0005             # 5 bps default per side
    slippage_ticks: float = 0.0              # fixed ticks added per side

    def fill_cost_decimal(
        self,
        price: float,
        quantity: int,
        side: str,
        product: ProductType,
        segment: Segment,
        instrument_type: str,
        charge_dp: bool = True,
    ) -> dict[str, Decimal]:
        """Exact Decimal breakdown of charges for one fill (INR, >= 0)."""
        inst_upper = instrument_type.upper()
        if inst_upper == "INDEX":
            raise ValueError(
                f"Spot index ({segment.value}/{instrument_type}) is non-tradable; "
                "use a tradable contract (EQUITY, FUTIDX, OPTIDX, FUTSTK, OPTSTK)."
            )
        if inst_upper not in ("EQUITY", "FUTIDX", "OPTIDX", "FUTSTK", "OPTSTK"):
            raise ValueError(f"Unsupported instrument_type: {instrument_type!r}")

        turnover = _d(price) * _d(quantity)
        is_buy = side == "BUY"
        is_fno = segment in (Segment.NSE_FNO,) or inst_upper != "EQUITY"
        is_opt = inst_upper.startswith("OPT")

        if product == ProductType.CNC:
            brokerage = Decimal(0)
        elif is_fno:
            brokerage = _d(self.brokerage_fno_flat)
        else:
            brokerage = min(_d(self.brokerage_cap_intraday), turnover * _d(self.brokerage_intraday_pct))

        if is_fno:
            if inst_upper.startswith("FUT"):
                stt = Decimal(0) if is_buy else turnover * _d(self.stt_futures_sell_pct)
            else:
                stt = Decimal(0) if is_buy else turnover * _d(self.stt_options_sell_pct)
        else:
            stt = (
                turnover * _d(self.stt_delivery_pct)
                if product == ProductType.CNC
                else (Decimal(0) if is_buy else turnover * _d(self.stt_intraday_sell_pct))
            )

        if is_fno:
            txn_rate = _d(self.txn_nse_futures_pct) if inst_upper.startswith("FUT") else _d(self.txn_nse_options_pct)
            txn = turnover * txn_rate
        else:
            txn = turnover * _d(self.txn_nse_equity_pct)

        sebi = turnover * _d(self.sebi_turnover_pct)
        ipft = turnover * _d(self.ipft_pct)
        dp_charge = (
            _d(self.dp_charge_delivery_sell)
            if (charge_dp and not is_fno and product == ProductType.CNC and not is_buy)
            else Decimal(0)
        )
        gst = (brokerage + txn + sebi + ipft + dp_charge) * _d(self.gst_pct)

        if not is_buy:
            stamp = Decimal(0)
        elif is_opt:
            stamp = turnover * _d(self.stamp_options_buy_pct)
        elif is_fno:
            stamp = turnover * _d(self.stamp_deriv_buy_pct)
        elif product == ProductType.CNC:
            stamp = turnover * _d(self.stamp_delivery_buy_pct)
        else:
            stamp = turnover * _d(self.stamp_intraday_buy_pct)

        return {
            "brokerage": _q(brokerage, _Q2),
            "stt": _q(stt, _Q2),
            "transaction": _q(txn, _Q4),
            "sebi": _q(sebi, _Q4),
            "ipft": _q(ipft, _Q6),
            "dp_charge": _q(dp_charge, _Q2),
            "gst": _q(gst, _Q2),
            "stamp": _q(stamp, _Q2),
        }

    def settlement_cost_decimal(
        self, settle_price: Decimal | float | str, quantity: int, *, is_long: bool, instrument_type: str
    ) -> dict[str, Decimal]:
        """Charges when an index contract is cash-settled at expiry (no order is placed, so no brokerage, exchange
        charge, SEBI fee or stamp duty). Only a long option settling in the money pays STT, on its intrinsic value.
        Dhan's ₹20 per exercised/assigned option is not modelled (see the module docstring)."""
        out = {k: Decimal(0) for k in ("brokerage", "stt", "transaction", "sebi", "ipft", "dp_charge", "gst", "stamp")}
        value = _d(settle_price) * _d(quantity)
        if instrument_type.upper().startswith("OPT") and is_long and value > 0:
            out["stt"] = _q(value * _d(self.stt_options_exercise_pct), _Q2)
        return out

    def fill_cost(
        self,
        price: float,
        quantity: int,
        side: str,
        product: ProductType,
        segment: Segment,
        instrument_type: str,
        charge_dp: bool = True,
    ) -> dict[str, float]:
        """Return a float breakdown of charges for one fill. All values >= 0 (INR)."""
        dec = self.fill_cost_decimal(price, quantity, side, product, segment, instrument_type, charge_dp=charge_dp)
        return {k: float(v) for k, v in dec.items()}

    def slippage_price(self, price: float, side: str, tick_size: float = 0.05, extra_pct: float = 0.0) -> float:
        """Adverse price adjustment applied to fills, snapped to `tick_size` using Decimal.

        `extra_pct` is an additional adverse fraction (half-spread, vol-scaled slippage) from the fill model.
        """
        p_dec = _d(price)
        slip = p_dec * (_d(self.slippage_pct) + _d(extra_pct)) + _d(self.slippage_ticks) * _d(tick_size)
        if slip == 0:
            return float(p_dec)
        raw = p_dec + slip if side == "BUY" else p_dec - slip
        t_dec = _d(tick_size)
        if t_dec > 0:
            raw = (raw / t_dec).quantize(Decimal(1), rounding=ROUND_HALF_UP) * t_dec
        return float(_q(raw, _Q6))


    def half_spread_price(self, price: float, side: str, *, spread_ticks: float, tick_size: float = 0.05) -> float:
        """Option fill price paying half the quoted bid-ask spread (QS-STR-08). The spread is given in ticks; half of an
        odd spread rounds UP to a whole tick (adverse). A sell never fills below one tick."""
        t_dec = _d(tick_size) if tick_size > 0 else Decimal("0.05")
        half_ticks = (_d(spread_ticks) / 2).to_integral_value(rounding=ROUND_CEILING)
        p_dec = _d(price)
        raw = p_dec + half_ticks * t_dec if side == "BUY" else max(p_dec - half_ticks * t_dec, t_dec)
        return float(_q(raw, _Q6))


def default_slippage_for(
    instrument_type: str,
    *,
    price: float = 100.0,
    is_expiry_day: bool = False,
    is_midcap: bool = False,
) -> tuple[float, float]:
    """Return `(slippage_pct, slippage_ticks)` defaults per Phase 0 Q10."""
    it = instrument_type.upper()
    if it == "FUTIDX":
        return 0.0, 2.0  # 2 ticks
    if it == "FUTSTK":
        return 0.0005, 0.0  # 5 bps
    if it in ("OPTIDX", "OPTSTK"):
        pct = 0.01 if (price < 50.0 or is_expiry_day) else 0.005
        return pct, 2.0  # 0.5% (1% low-premium/expiry), min 2 ticks
    return (0.0015 if is_midcap else 0.0008), 0.0  # 8 bps liquid, 15 bps midcap


def reconcile_contract_note(
    fills: pd.DataFrame,
    actual_charges: dict[str, float],
) -> dict[str, Any]:
    """Compare modelled fill charges against a pasted Dhan contract note summary."""
    charge_cols = ["brokerage", "stt", "transaction", "sebi", "ipft", "dp_charge", "gst", "stamp"]
    modelled: dict[str, float] = {}
    for col in charge_cols:
        if not fills.empty and col in fills.columns:
            modelled[col] = round(float(pd.to_numeric(fills[col], errors="coerce").fillna(0.0).sum()), 2)
        else:
            modelled[col] = 0.0
    modelled["total"] = round(sum(modelled[c] for c in charge_cols), 2)

    actual_norm: dict[str, float] = {c: round(float(actual_charges.get(c, 0.0)), 2) for c in charge_cols}
    actual_total = actual_charges.get("total")
    actual_norm["total"] = round(
        float(actual_total) if actual_total is not None else sum(actual_norm[c] for c in charge_cols),
        2,
    )

    line_items = []
    for k in [*charge_cols, "total"]:
        m_val = modelled[k]
        a_val = actual_norm[k]
        diff = round(a_val - m_val, 2)
        pct_diff = round((diff / m_val * 100.0), 2) if m_val > 0 else (0.0 if a_val == 0 else 100.0)
        line_items.append({"item": k, "modelled_inr": m_val, "actual_inr": a_val, "diff_inr": diff, "diff_pct": pct_diff})

    return {
        "modelled_total_inr": modelled["total"],
        "actual_total_inr": actual_norm["total"],
        "total_diff_inr": round(actual_norm["total"] - modelled["total"], 2),
        "line_items": line_items,
    }
