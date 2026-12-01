/** Backtest fill-realism form state (server: algo_dashboard/backtest/fillmodel.py). */

export interface FillPayload {
  fill_price: "open" | "close";
  latency_bars: number;
  spread_bps: number;
  slippage_vol_mult: number;
  max_participation: number; // fraction 0..1
}

/** Strings while typing; participation is entered as a percent. */
export interface FillForm {
  fill_price: "open" | "close";
  latency_bars: string;
  spread_bps: string;
  slippage_vol_mult: string;
  max_participation_pct: string;
}

export const DEFAULT_FILL: FillForm = {
  fill_price: "open", latency_bars: "0", spread_bps: "0", slippage_vol_mult: "0", max_participation_pct: "0",
};

export function toFillPayload(f: FillForm): FillPayload {
  return {
    fill_price: f.fill_price,
    latency_bars: Number(f.latency_bars),
    spread_bps: Number(f.spread_bps),
    slippage_vol_mult: Number(f.slippage_vol_mult),
    max_participation: Number(f.max_participation_pct) / 100,
  };
}

export function fromServerFill(p: Partial<FillPayload> | null | undefined): FillForm {
  if (!p) return { ...DEFAULT_FILL };
  return {
    fill_price: p.fill_price ?? "open",
    latency_bars: String(p.latency_bars ?? 0),
    spread_bps: String(p.spread_bps ?? 0),
    slippage_vol_mult: String(p.slippage_vol_mult ?? 0),
    max_participation_pct: String(Math.round((p.max_participation ?? 0) * 10000) / 100),
  };
}

const num = (s: string) => (s.trim() === "" ? NaN : Number(s));

/** Same bounds as the server's FillModel; null when valid. */
export function fillError(f: FillForm): string | null {
  const lat = num(f.latency_bars);
  if (!(Number.isInteger(lat) && lat >= 0 && lat <= 10)) return "Latency must be a whole number of bars, 0–10";
  const sp = num(f.spread_bps);
  if (!(sp >= 0 && sp <= 1000)) return "Spread must be 0–1000 bps";
  const v = num(f.slippage_vol_mult);
  if (!(v >= 0 && v <= 10)) return "Vol-scaled slippage multiple must be 0–10";
  const p = num(f.max_participation_pct);
  if (!(p >= 0 && p <= 100)) return "Max participation must be 0–100 %";
  return null;
}
