/** Position-sizing types, mode metadata, and defaults shared by API contracts and forms. */

export type SizingMode = "fixed_qty" | "fixed_notional" | "pct_equity" | "vol_target" | "risk_per_trade";

export interface SizingPayload {
  mode: SizingMode;
  value: number;
  max_position_pct: number;
  vol_lookback: number;
}

/** Form state keeps strings so partially typed numbers are not mangled. */
export interface SizingForm {
  mode: SizingMode;
  value: string;
  max_position_pct: string;
  vol_lookback: string;
}

export const SIZING_MODES: { id: SizingMode; label: string; valueLabel: string; hint: string }[] = [
  { id: "fixed_qty", label: "Fixed quantity", valueLabel: "UNITS", hint: "Same number of shares/contracts every entry (lot-floored)." },
  { id: "fixed_notional", label: "Fixed ₹ per position", valueLabel: "₹ NOTIONAL", hint: "Quantity = ₹ amount ÷ price." },
  { id: "pct_equity", label: "% of equity", valueLabel: "% OF EQUITY", hint: "Notional = % of current equity (compounds with P&L)." },
  { id: "vol_target", label: "Volatility target", valueLabel: "% ANNUAL VOL OF EQUITY", hint: "Smaller size in volatile names. Needs daily history." },
  { id: "risk_per_trade", label: "Risk per trade", valueLabel: "% OF EQUITY AT RISK", hint: "Size so a stop-out loses this %. The strategy must pass a stop." },
];

export const DEFAULT_SIZING: SizingForm = {
  mode: "fixed_qty",
  value: "1",
  max_position_pct: "100",
  vol_lookback: "20",
};
