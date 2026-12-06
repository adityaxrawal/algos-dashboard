/** F&O block conversion between form state and API payload (server: services/backtest.normalise_fno). */

import { DEFAULT_FNO, type FnoForm, type FnoPayload } from "./fnoTypes";

const OPTIONAL_NUM_FIELDS = [
  ["short_option_margin_pct", 0.01],
  ["futures_margin_pct", 0.01],
  ["expiry_exit_days", 1],
  ["index_expiry_exit_days", 1],
  ["option_spread_ticks", 1],
] as const;

export function toFnoPayload(f: FnoForm): FnoPayload | undefined {
  if (!f.enabled) return undefined;
  const out: FnoPayload = {
    underlyings: f.underlyings.map((u) => ({ symbol: u.symbol.trim().toUpperCase(), security_id: u.security_id.trim(), kind: u.kind })),
    options: f.options,
    futures: f.futures,
    expiry_kind: f.expiry_kind,
    expiry_code: Number(f.expiry_code),
    offsets: Number(f.offsets),
    types: f.types,
    interval: Number(f.interval),
    allow_shorts: f.allow_shorts,
  };
  for (const [key, scale] of OPTIONAL_NUM_FIELDS) {
    if (f[key].trim() !== "") out[key] = Number(f[key]) * scale;
  }
  return out;
}

const pctStr = (v: number | null | undefined) =>
  v === null || v === undefined ? "" : String(Math.round(v * 10000) / 100);

const numStr = (v: number | null | undefined) =>
  v === null || v === undefined ? "" : String(v);

export function fromServerFno(p: Partial<FnoPayload> | null | undefined): FnoForm {
  if (!p?.underlyings?.length) return { ...DEFAULT_FNO, underlyings: [] };
  return {
    enabled: true,
    underlyings: p.underlyings.map((u) => ({ ...u })),
    options: p.options ?? true,
    futures: p.futures ?? false,
    expiry_kind: p.expiry_kind ?? "weekly",
    expiry_code: String(p.expiry_code ?? 1),
    offsets: String(p.offsets ?? 3),
    types: p.types ?? ["CE", "PE"],
    interval: String(p.interval ?? 5),
    allow_shorts: p.allow_shorts ?? true,
    short_option_margin_pct: pctStr(p.short_option_margin_pct),
    futures_margin_pct: pctStr(p.futures_margin_pct),
    expiry_exit_days: numStr(p.expiry_exit_days),
    index_expiry_exit_days: numStr(p.index_expiry_exit_days),
    option_spread_ticks: numStr(p.option_spread_ticks),
  };
}
