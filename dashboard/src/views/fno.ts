/** F&O block of a backtest/research request (server: services/backtest.normalise_fno). */

export interface FnoUnderlying { symbol: string; security_id: string; kind: "index" | "stock" }
export interface FnoPayload {
  underlyings: FnoUnderlying[]; options: boolean; futures: boolean; expiry_kind: "weekly" | "monthly"; expiry_code: number;
  offsets: number; types: ("CE" | "PE")[]; interval: number; allow_shorts: boolean;
  short_option_margin_pct?: number; futures_margin_pct?: number; expiry_exit_days?: number; index_expiry_exit_days?: number;
  option_spread_ticks?: number;
}

/** Strings while typing; blank margin/exit fields mean "use the Settings default". Margins are entered as percent. */
export interface FnoForm {
  enabled: boolean; underlyings: FnoUnderlying[]; options: boolean; futures: boolean; expiry_kind: "weekly" | "monthly"; expiry_code: string;
  offsets: string; types: ("CE" | "PE")[]; interval: string; allow_shorts: boolean;
  short_option_margin_pct: string; futures_margin_pct: string; expiry_exit_days: string; index_expiry_exit_days: string;
  option_spread_ticks: string;
}

export const DEFAULT_FNO: FnoForm = {
  enabled: false, underlyings: [], options: true, futures: false, expiry_kind: "weekly", expiry_code: "1", offsets: "3", types: ["CE", "PE"],
  interval: "5", allow_shorts: true, short_option_margin_pct: "", futures_margin_pct: "", expiry_exit_days: "", index_expiry_exit_days: "",
  option_spread_ticks: "",
};

const INDEXES = new Set(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"]);
export const defaultKind = (symbol: string): "index" | "stock" => (INDEXES.has(symbol.trim().toUpperCase()) ? "index" : "stock");

const blank = (s: string) => s.trim() === "";
const num = (s: string) => (blank(s) ? NaN : Number(s));

export function toFnoPayload(f: FnoForm): FnoPayload | undefined {
  if (!f.enabled) return undefined;
  const out: FnoPayload = {
    underlyings: f.underlyings.map((u) => ({ symbol: u.symbol.trim().toUpperCase(), security_id: u.security_id.trim(), kind: u.kind })),
    options: f.options, futures: f.futures, expiry_kind: f.expiry_kind, expiry_code: Number(f.expiry_code), offsets: Number(f.offsets),
    types: f.types, interval: Number(f.interval), allow_shorts: f.allow_shorts,
  };
  if (!blank(f.short_option_margin_pct)) out.short_option_margin_pct = Number(f.short_option_margin_pct) / 100;
  if (!blank(f.futures_margin_pct)) out.futures_margin_pct = Number(f.futures_margin_pct) / 100;
  if (!blank(f.expiry_exit_days)) out.expiry_exit_days = Number(f.expiry_exit_days);
  if (!blank(f.index_expiry_exit_days)) out.index_expiry_exit_days = Number(f.index_expiry_exit_days);
  if (!blank(f.option_spread_ticks)) out.option_spread_ticks = Number(f.option_spread_ticks);
  return out;
}

/** `timeframe` is the run's timeframe (F&O data must match it: options intraday at `interval`, futures daily). */
export function fnoError(f: FnoForm, timeframe: string): string | null {
  if (!f.enabled) return null;
  if (f.underlyings.length === 0) return "Add at least one F&O underlying";
  if (f.underlyings.some((u) => !u.symbol.trim())) return "Every underlying needs a symbol";
  if (f.underlyings.some((u) => !u.security_id.trim())) return "Every underlying needs its Dhan security id";
  if (!f.options && !f.futures) return "Enable options or futures";
  if (f.options && f.futures) return "Run options and futures separately (expired options are intraday, expired futures daily)";
  if (f.futures && timeframe !== "daily") return "Expired futures are available as daily bars only — set the timeframe to daily";
  if (f.options && timeframe !== `${f.interval}m`) return `Timeframe must be ${f.interval}m to match the option interval (expired options are intraday)`;
  if (!(Number.isInteger(num(f.expiry_code)) && num(f.expiry_code) >= 1 && num(f.expiry_code) <= 3)) return "Expiry code must be 1–3";
  if (!(Number.isInteger(num(f.offsets)) && num(f.offsets) >= 0 && num(f.offsets) <= 10)) return "Strike offsets must be 0–10";
  if (f.options && f.types.length === 0) return "Pick CE or PE";
  if (![1, 5, 15, 25, 60].includes(num(f.interval))) return "Interval must be 1, 5, 15, 25 or 60 minutes";
  for (const k of ["short_option_margin_pct", "futures_margin_pct"] as const) {
    if (!blank(f[k]) && !(num(f[k]) > 0 && num(f[k]) <= 100)) return `Margin % must be above 0 and at most 100 (${k.replace(/_/g, " ")})`;
  }
  for (const k of ["expiry_exit_days", "index_expiry_exit_days"] as const) {
    if (!blank(f[k]) && !(Number.isInteger(num(f[k])) && num(f[k]) >= 0 && num(f[k]) <= 10)) return "Expiry exit days must be 0–10";
  }
  if (!blank(f.option_spread_ticks) && !(Number.isInteger(num(f.option_spread_ticks)) && num(f.option_spread_ticks) >= 0 && num(f.option_spread_ticks) <= 100)) {
    return "Option spread must be a whole number of ticks, 0–100";
  }
  return null;
}

/** F&O block of a PAPER/LIVE deployment. The underlyings must also be among the deployment's instruments (they supply the spot price). */
export function fnoDeployError(f: FnoForm, instrumentSymbols: string[]): string | null {
  if (!f.enabled) return null;
  if (f.underlyings.length === 0) return "Add at least one F&O underlying";
  if (f.underlyings.some((u) => !u.symbol.trim() || !u.security_id.trim())) return "Every underlying needs a symbol and its Dhan security id";
  const have = new Set(instrumentSymbols.map((s) => s.toUpperCase()));
  const missing = f.underlyings.map((u) => u.symbol.trim().toUpperCase()).filter((s) => !have.has(s));
  if (missing.length) return `Add ${missing.join(", ")} to the deployment's instruments too (they supply the live spot price)`;
  if (!f.options && !f.futures) return "Enable options and/or futures";
  if (f.options && f.types.length === 0) return "Pick CE or PE";
  if (!(Number.isInteger(num(f.expiry_code)) && num(f.expiry_code) >= 1 && num(f.expiry_code) <= 3)) return "Expiries to load must be 1–3";
  if (!(Number.isInteger(num(f.offsets)) && num(f.offsets) >= 0 && num(f.offsets) <= 10)) return "Strikes either side of ATM must be 0–10";
  for (const k of ["short_option_margin_pct", "futures_margin_pct"] as const) {
    if (!blank(f[k]) && !(num(f[k]) > 0 && num(f[k]) <= 100)) return "Margin % must be above 0 and at most 100";
  }
  for (const k of ["expiry_exit_days", "index_expiry_exit_days"] as const) {
    if (!blank(f[k]) && !(Number.isInteger(num(f[k])) && num(f[k]) >= 0 && num(f[k]) <= 10)) return "Expiry exit days must be 0–10";
  }
  return null;
}

export function fromServerFno(p: Partial<FnoPayload> | null | undefined): FnoForm {
  if (!p || !p.underlyings || p.underlyings.length === 0) return { ...DEFAULT_FNO, underlyings: [] };
  const pct = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(Math.round(v * 10000) / 100));
  const n = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(v));
  return {
    enabled: true, underlyings: p.underlyings.map((u) => ({ ...u })), options: p.options ?? true, futures: p.futures ?? false,
    expiry_kind: p.expiry_kind ?? "weekly", expiry_code: String(p.expiry_code ?? 1), offsets: String(p.offsets ?? 3), types: p.types ?? ["CE", "PE"],
    interval: String(p.interval ?? 5), allow_shorts: p.allow_shorts ?? true, short_option_margin_pct: pct(p.short_option_margin_pct),
    futures_margin_pct: pct(p.futures_margin_pct), expiry_exit_days: n(p.expiry_exit_days), index_expiry_exit_days: n(p.index_expiry_exit_days),
    option_spread_ticks: n(p.option_spread_ticks),
  };
}
