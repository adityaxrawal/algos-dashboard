"""Indian market transaction cost model (Dhan schedule, configurable).

All rates are defaults taken from Dhan's published pricing (see
docs/03-dhan-integration.md) and should be re-verified against a real contract
note — statutory rates change with budgets/circulars. Slippage is separate and
strategy-dependent.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..types import ProductType, Segment


@dataclass
class CostModel:
    # Brokerage (Dhan): delivery equity free; intraday equity min(20, 0.03%);
    # all F&O flat 20/order.
    brokerage_cap_intraday: float = 20.0
    brokerage_intraday_pct: float = 0.0003
    brokerage_fno_flat: float = 20.0

    # Statutory (approx; verify against contract note)
    stt_intraday_sell_pct: float = 0.00025   # 0.025% on sell (equity intraday)
    stt_delivery_pct: float = 0.001          # 0.1% buy & sell (delivery)
    stt_futures_sell_pct: float = 0.0002     # 0.02% on sell (futures)
    stt_options_sell_pct: float = 0.001      # 0.1% on sell of premium (options)

    txn_nse_equity_pct: float = 0.000030699
    txn_nse_futures_pct: float = 0.0000173
    txn_nse_options_pct: float = 0.0003503   # 0.03503% on premium (NSE; was 10x too low)

    sebi_turnover_pct: float = 0.000001      # 0.0001%
    ipft_pct: float = 0.000000001            # 0.0000001%

    stamp_intraday_buy_pct: float = 0.00003  # 0.003% on buy
    stamp_delivery_buy_pct: float = 0.00015  # 0.015% on buy
    stamp_deriv_buy_pct: float = 0.00002     # 0.002% on buy

    dp_charge_delivery_sell: float = 16.0    # Dhan + CDSL DP charge per delivery SELL fill (before 18% GST)

    gst_pct: float = 0.18                    # 18% on brokerage + txn + sebi + ipft + dp_charge

    # Slippage: fraction of price per side (set per-strategy via engine config)
    slippage_pct: float = 0.0005             # 5 bps default per side
    slippage_ticks: float = 0.0              # fixed ticks added per side (F&O)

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
        """Return a breakdown of charges for one fill. All values >= 0 (INR)."""
        inst_upper = instrument_type.upper()
        if inst_upper == "INDEX":
            raise ValueError(
                f"Spot index ({segment.value}/{instrument_type}) is non-tradable; "
                "use a tradable contract (EQUITY, FUTIDX, OPTIDX, FUTSTK, OPTSTK)."
            )
        if inst_upper not in ("EQUITY", "FUTIDX", "OPTIDX", "FUTSTK", "OPTSTK"):
            raise ValueError(f"Unsupported instrument_type: {instrument_type!r}")

        turnover = price * quantity
        is_buy = side == "BUY"
        is_fno = segment in (Segment.NSE_FNO,) or inst_upper != "EQUITY"

        # Brokerage
        if product == ProductType.CNC:
            brokerage = 0.0
        elif is_fno:
            brokerage = self.brokerage_fno_flat
        else:
            brokerage = min(self.brokerage_cap_intraday, turnover * self.brokerage_intraday_pct)

        # STT (charged on the taxed leg)
        if is_fno:
            if inst_upper.startswith("FUT"):
                stt = 0.0 if is_buy else turnover * self.stt_futures_sell_pct
            else:
                stt = 0.0 if is_buy else turnover * self.stt_options_sell_pct
        else:
            stt = turnover * self.stt_delivery_pct if product == ProductType.CNC else (
                0.0 if is_buy else turnover * self.stt_intraday_sell_pct
            )

        # Exchange transaction charges
        if is_fno:
            txn = turnover * (self.txn_nse_futures_pct if inst_upper.startswith("FUT") else self.txn_nse_options_pct)
        else:
            txn = turnover * self.txn_nse_equity_pct

        sebi = turnover * self.sebi_turnover_pct
        ipft = turnover * self.ipft_pct
        dp_charge = (
            self.dp_charge_delivery_sell
            if (charge_dp and not is_fno and product == ProductType.CNC and not is_buy)
            else 0.0
        )
        gst = (brokerage + txn + sebi + ipft + dp_charge) * self.gst_pct

        if not is_buy:
            stamp = 0.0
        elif is_fno:
            stamp = turnover * self.stamp_deriv_buy_pct
        elif product == ProductType.CNC:
            stamp = turnover * self.stamp_delivery_buy_pct
        else:
            stamp = turnover * self.stamp_intraday_buy_pct

        return {
            "brokerage": round(brokerage, 2),
            "stt": round(stt, 2),
            "transaction": round(txn, 4),
            "sebi": round(sebi, 4),
            "ipft": round(ipft, 6),
            "dp_charge": round(dp_charge, 2),
            "gst": round(gst, 2),
            "stamp": round(stamp, 2),
        }

    def slippage_price(self, price: float, side: str, tick_size: float = 0.05) -> float:
        """Adverse price adjustment applied to fills, snapped to `tick_size` when slippage > 0."""
        slip = price * self.slippage_pct + self.slippage_ticks * tick_size
        if slip == 0:
            return price
        raw = price + slip if side == "BUY" else price - slip
        if tick_size and tick_size > 0:
            raw = round(raw / tick_size) * tick_size
        return round(raw, 6)
