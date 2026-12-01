/** Position-sizing form state shared by the Backtest Lab and Create Deployment (server: algo_dashboard/sizing.py). */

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

export const DEFAULT_SIZING: SizingForm = { mode: "fixed_qty", value: "1", max_position_pct: "100", vol_lookback: "20" };

export function toPayload(f: SizingForm): SizingPayload {
  return { mode: f.mode, value: Number(f.value), max_position_pct: Number(f.max_position_pct), vol_lookback: Number(f.vol_lookback) };
}

export function fromServer(p: Partial<SizingPayload> | null | undefined): SizingForm {
  if (!p || !p.mode) return { ...DEFAULT_SIZING };
  return {
    mode: p.mode,
    value: String(p.value ?? 1),
    max_position_pct: String(p.max_position_pct ?? 100),
    vol_lookback: String(p.vol_lookback ?? 20),
  };
}

/** Same rules as the server's SizingConfig; null when valid. */
export function sizingError(f: SizingForm): string | null {
  const value = Number(f.value);
  if (f.value.trim() === "" || !Number.isFinite(value)) return "Sizing value must be a number";
  if (value < 0) return "Sizing value must be ≥ 0";
  if (f.mode !== "fixed_qty" && value <= 0) return "Sizing value must be > 0 for this mode";
  if ((f.mode === "pct_equity" || f.mode === "risk_per_trade") && value > 100) return "Percentage sizing must be ≤ 100";
  const cap = Number(f.max_position_pct);
  if (!(cap > 0 && cap <= 100)) return "Position cap must be in (0, 100]";
  const lb = Number(f.vol_lookback);
  if (!(Number.isInteger(lb) && lb >= 2 && lb <= 500)) return "Vol lookback must be an integer between 2 and 500";
  return null;
}
