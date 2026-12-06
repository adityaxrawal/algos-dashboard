/** F&O form validation for backtest/research and live/paper deployments. */

import type { FnoForm } from "./fnoTypes";

const blank = (s: string) => s.trim() === "";
const num = (s: string) => (blank(s) ? NaN : Number(s));

function intInRange(v: string, min: number, max: number): boolean {
  const n = num(v);
  return Number.isInteger(n) && n >= min && n <= max;
}

function underlyingsError(f: FnoForm): string | null {
  if (f.underlyings.length === 0) return "Add at least one F&O underlying";
  if (f.underlyings.some((u) => !u.symbol.trim())) return "Every underlying needs a symbol";
  if (f.underlyings.some((u) => !u.security_id.trim())) return "Every underlying needs its Dhan security id";
  return null;
}

function marginFieldError(f: FnoForm): string | null {
  for (const k of ["short_option_margin_pct", "futures_margin_pct"] as const) {
    const val = num(f[k]);
    if (!blank(f[k]) && (val <= 0 || val > 100)) {
      return `Margin % must be above 0 and at most 100 (${k.replace(/_/g, " ")})`;
    }
  }
  return null;
}

function exitDaysError(f: FnoForm): string | null {
  for (const k of ["expiry_exit_days", "index_expiry_exit_days"] as const) {
    if (!blank(f[k]) && !intInRange(f[k], 0, 10)) return "Expiry exit days must be 0–10";
  }
  return null;
}

function baseFnoError(f: FnoForm, expiryLabel: string, offsetsLabel: string): string | null {
  const uErr = underlyingsError(f);
  if (uErr) return uErr;
  if (f.options && f.types.length === 0) return "Pick CE or PE";
  if (!intInRange(f.expiry_code, 1, 3)) return `${expiryLabel} must be 1–3`;
  if (!intInRange(f.offsets, 0, 10)) return `${offsetsLabel} must be 0–10`;
  return marginFieldError(f) ?? exitDaysError(f);
}

/** `timeframe` is the run's timeframe (F&O data must match it: options intraday at `interval`, futures daily). */
export function fnoError(f: FnoForm, timeframe: string): string | null {
  if (!f.enabled) return null;
  if (!f.options && !f.futures) return "Enable options or futures";
  if (f.options && f.futures) return "Run options and futures separately (expired options are intraday, expired futures daily)";
  if (f.futures && timeframe !== "daily") return "Expired futures are available as daily bars only — set the timeframe to daily";
  if (f.options && timeframe !== `${f.interval}m`) return `Timeframe must be ${f.interval}m to match the option interval (expired options are intraday)`;
  const base = baseFnoError(f, "Expiry code", "Strike offsets");
  if (base) return base;
  if (![1, 5, 15, 25, 60].includes(num(f.interval))) return "Interval must be 1, 5, 15, 25 or 60 minutes";
  if (!blank(f.option_spread_ticks) && !intInRange(f.option_spread_ticks, 0, 100)) {
    return "Option spread must be a whole number of ticks, 0–100";
  }
  return null;
}

/** F&O block of a PAPER/LIVE deployment. The underlyings must also be among the deployment's instruments (they supply the spot price). */
export function fnoDeployError(f: FnoForm, instrumentSymbols: string[]): string | null {
  if (!f.enabled) return null;
  if (!f.options && !f.futures) return "Enable options and/or futures";
  const base = baseFnoError(f, "Expiries to load", "Strikes either side of ATM");
  if (base) return base;
  const have = new Set(instrumentSymbols.map((s) => s.toUpperCase()));
  const missing = f.underlyings.map((u) => u.symbol.trim().toUpperCase()).filter((s) => !have.has(s));
  if (missing.length) return `Add ${missing.join(", ")} to the deployment's instruments too (they supply the live spot price)`;
  return null;
}
