/** Position-sizing form state conversion & validation (server: algo_dashboard/sizing.py). */

import { DEFAULT_SIZING, type SizingForm, type SizingPayload } from "./sizingTypes";

export function toPayload(f: SizingForm): SizingPayload {
  return {
    mode: f.mode,
    value: Number(f.value),
    max_position_pct: Number(f.max_position_pct),
    vol_lookback: Number(f.vol_lookback),
  };
}

export function fromServer(p: Partial<SizingPayload> | null | undefined): SizingForm {
  if (!p?.mode) return { ...DEFAULT_SIZING };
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
