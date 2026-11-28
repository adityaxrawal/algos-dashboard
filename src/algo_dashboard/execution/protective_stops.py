"""Exchange-side protective stop manager + SL-L option protection & escalation."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..types import Instrument, OrderIntent, OrderType, ProductType, Side

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProtectiveStopConfig:
    options_band_pct: float = 0.015       # 1.5% beyond trigger for STOP_LOSS (SL-L)
    options_min_ticks: int = 2
    escalation_timeout_s: float = 5.0
    escalation_slippage_pct: float = 0.03
    max_retries: int = 2


@dataclass
class ProtectiveStopRecord:
    symbol: str
    order_id: str
    stop_price: float
    limit_price: float | None
    protected_qty: int
    exit_side: Side
    product: ProductType
    triggered_at: datetime | None = None
    escalated: bool = False


def compute_option_stop_limit(
    trigger_price: float,
    exit_side: Side,
    instrument: Instrument,
    *,
    band_pct: float = 0.015,
    min_ticks: int = 2,
) -> float:
    """Compute STOP_LOSS (SL-L) limit price beyond trigger, snapped to tick size."""
    tick = max(float(instrument.tick_size or 0.05), 0.01)
    pad = max(min_ticks * tick, abs(trigger_price) * band_pct)
    raw = (trigger_price - pad) if exit_side == Side.SELL else (trigger_price + pad)
    snapped = round(round(raw / tick) * tick, 4)
    return max(tick, snapped)


def snap_to_tick(price: float, tick_size: float) -> float:
    tick = max(float(tick_size or 0.05), 0.01)
    return max(tick, round(round(price / tick) * tick, 4))


class ProtectiveStopManager:
    """Guarantees an exchange-side stop sits against every open live position."""

    def __init__(self, config: ProtectiveStopConfig | None = None) -> None:
        self.cfg = config or ProtectiveStopConfig()
        self.stops: dict[str, ProtectiveStopRecord] = {}

    def sync_stop(
        self,
        broker,
        *,
        symbol: str,
        position_qty: int,
        product: ProductType,
        stop_price: float,
        instrument: Instrument,
        ref_price: float,
        notifier=None,
    ) -> dict[str, Any]:
        """Ensure an active protective stop matches `abs(position_qty)`.

        Handles initial entries, `PART_TRADED` quantity increases via modify/replace,
        cancel-fill race checks (`broker.positions()`), and emergency market flatten if
        protective stop placement fails after retries.
        """
        abs_qty = abs(int(position_qty))
        if abs_qty == 0:
            self.cancel_for_exit(broker, symbol)
            return {"status": "flat"}

        exit_side = Side.SELL if position_qty > 0 else Side.BUY
        tick = max(float(instrument.tick_size or 0.05), 0.01)
        trig = snap_to_tick(stop_price, tick)
        is_opt = instrument.instrument_type.upper().startswith("OPT")
        order_type = OrderType.STOP_LIMIT if is_opt else OrderType.STOP_MARKET
        lim = (
            compute_option_stop_limit(
                trig,
                exit_side,
                instrument,
                band_pct=self.cfg.options_band_pct,
                min_ticks=self.cfg.options_min_ticks,
            )
            if is_opt
            else None
        )

        existing = self.stops.get(symbol)
        if existing is not None:
            if (
                existing.protected_qty == abs_qty
                and existing.exit_side == exit_side
                and abs(existing.stop_price - trig) < tick * 0.5
            ):
                return {"status": "unchanged", "order_id": existing.order_id}

            # Prefer modifying existing protective stop on partial fill or trail update
            if hasattr(broker, "modify") and existing.order_id:
                try:
                    modified = broker.modify(
                        existing.order_id,
                        order_type=order_type,
                        quantity=abs_qty,
                        price=lim or 0.0,
                        trigger_price=trig,
                    )
                    if modified:
                        existing.protected_qty = abs_qty
                        existing.stop_price = trig
                        existing.limit_price = lim
                        existing.exit_side = exit_side
                        return {"status": "modified", "order_id": existing.order_id}
                except Exception as exc:  # noqa: BLE001
                    logger.warning("protective stop modify failed for %s: %s", symbol, exc)

            # Cancel existing and verify broker position did NOT fill during cancel race
            self.cancel_for_exit(broker, symbol)
            try:
                live_pos = broker.positions().get(symbol, 0)
            except Exception:  # noqa: BLE001
                live_pos = position_qty
            if live_pos == 0:
                return {"status": "already_closed_in_race"}
            abs_qty = abs(int(live_pos))

        intent = OrderIntent(
            symbol=symbol,
            side=exit_side,
            quantity=abs_qty,
            order_type=order_type,
            limit_price=lim,
            stop_price=trig,
            product=product,
            tag=f"sl-{symbol[:16]}",
            reason="protective stop",
        )

        last_err = ""
        for attempt in range(self.cfg.max_retries + 1):
            try:
                res = broker.place(intent, instrument, ref_price, timeout_s=0.0)
            except TypeError:
                res = broker.place(intent, instrument, ref_price)
            if res.ok and res.order_id:
                self.stops[symbol] = ProtectiveStopRecord(
                    symbol=symbol,
                    order_id=res.order_id,
                    stop_price=trig,
                    limit_price=lim,
                    protected_qty=abs_qty,
                    exit_side=exit_side,
                    product=product,
                )
                return {"status": "placed", "order_id": res.order_id, "order_type": order_type.value}
            last_err = res.message or f"attempt {attempt + 1} failed"

        # Placement failed after retries -> immediately close unprotected position at MARKET
        logger.critical("Protective stop placement failed for %s (%s) — emergency flatten", symbol, last_err)
        if notifier is not None:
            notifier.send(f"CRITICAL: protective stop failed for {symbol} ({last_err}); flattening MARKET", level="error")
        flatten = OrderIntent(
            symbol=symbol,
            side=exit_side,
            quantity=abs_qty,
            order_type=OrderType.MARKET,
            product=product,
            tag=f"emg-{symbol[:15]}",
            reason="unprotected stop fallback flatten",
        )
        try:
            broker.place(flatten, instrument, ref_price, timeout_s=0.0)
        except TypeError:
            broker.place(flatten, instrument, ref_price)
        self.stops.pop(symbol, None)
        return {"status": "emergency_flattened", "error": last_err}

    def check_escalation(
        self,
        broker,
        *,
        symbol: str,
        instrument: Instrument,
        ref_price: float,
        now: datetime,
        notifier=None,
    ) -> dict[str, Any]:
        """Escalate a triggered option SL-L order if unfilled past `escalation_timeout_s`."""
        rec = self.stops.get(symbol)
        if rec is None or not rec.order_id or rec.limit_price is None:
            return {"escalated": False}
        triggered = (
            (rec.exit_side == Side.SELL and ref_price <= rec.stop_price)
            or (rec.exit_side == Side.BUY and ref_price >= rec.stop_price)
        )
        if not triggered:
            rec.triggered_at = None
            return {"escalated": False}
        if rec.triggered_at is None:
            rec.triggered_at = now
            return {"escalated": False, "triggered_now": True}
        if rec.escalated:
            return {"escalated": False}
        elapsed = (now - rec.triggered_at).total_seconds()
        if elapsed < self.cfg.escalation_timeout_s:
            return {"escalated": False, "elapsed_s": elapsed}

        # Escalate to a wide marketable limit / immediate exit
        tick = max(float(instrument.tick_size or 0.05), 0.01)
        band = max(abs(ref_price) * self.cfg.escalation_slippage_pct, tick * 5)
        mkt_lim = snap_to_tick((ref_price - band) if rec.exit_side == Side.SELL else (ref_price + band), tick)
        escalated_ok = False
        if hasattr(broker, "modify"):
            try:
                escalated_ok = bool(
                    broker.modify(
                        rec.order_id,
                        order_type=OrderType.LIMIT,
                        quantity=rec.protected_qty,
                        price=mkt_lim,
                        trigger_price=0.0,
                    )
                )
            except Exception:  # noqa: BLE001
                escalated_ok = False
        if not escalated_ok:
            broker.cancel(rec.order_id)
            mkt = OrderIntent(
                symbol=symbol,
                side=rec.exit_side,
                quantity=rec.protected_qty,
                order_type=OrderType.LIMIT,
                limit_price=mkt_lim,
                product=rec.product,
                tag=f"esc-{symbol[:15]}",
                reason="sl-l escalation exit",
            )
            res = broker.place(mkt, instrument, ref_price, timeout_s=0.0)
            if res.ok and res.order_id:
                rec.order_id = res.order_id
            escalated_ok = res.ok
        rec.escalated = True
        if notifier is not None:
            notifier.send(f"ESCALATED option SL-L stop for {symbol} @ limit {mkt_lim}", level="warning")
        return {"escalated": escalated_ok, "limit_price": mkt_lim}

    def cancel_for_exit(self, broker, symbol: str) -> bool:
        """Cancel resting protective stop before manual/target/EOD exit."""
        rec = self.stops.pop(symbol, None)
        if rec is None or not rec.order_id:
            return True
        try:
            return bool(broker.cancel(rec.order_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to cancel protective stop %s for %s: %s", rec.order_id, symbol, exc)
            return False
