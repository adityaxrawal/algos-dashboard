/** Universe + liquidity form state shared by the Backtest Lab and Research (server: services/backtest.normalise_universe). */

export interface UniversePayload { name: string | null; min_adv_inr: number; min_price: number; adv_window: number }
export interface UniverseForm { name: string | null; min_adv_inr: string; min_price: string; adv_window: string }

export const DEFAULT_UNIVERSE: UniverseForm = { name: null, min_adv_inr: "0", min_price: "0", adv_window: "20" };

export function toUniversePayload(f: UniverseForm): UniversePayload {
  return { name: f.name || null, min_adv_inr: Number(f.min_adv_inr), min_price: Number(f.min_price), adv_window: Number(f.adv_window) };
}

export function fromServerUniverse(p: Partial<UniversePayload> | null | undefined): UniverseForm {
  if (!p) return { ...DEFAULT_UNIVERSE };
  return {
    name: p.name ?? null,
    min_adv_inr: String(p.min_adv_inr ?? 0),
    min_price: String(p.min_price ?? 0),
    adv_window: String(p.adv_window ?? 20),
  };
}

const num = (s: string) => (s.trim() === "" ? NaN : Number(s));

export function universeError(f: UniverseForm): string | null {
  if (!(num(f.min_adv_inr) >= 0)) return "Min turnover must be a number ≥ 0";
  if (!(num(f.min_price) >= 0)) return "Min price must be a number ≥ 0";
  const w = num(f.adv_window);
  if (!(Number.isInteger(w) && w >= 2 && w <= 250)) return "Liquidity window must be a whole number of days, 2–250";
  return null;
}

/** "tcs, INFY wipro" → ["TCS","INFY","WIPRO"] (upper-cased, de-duplicated, order kept). */
export function parseSymbols(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).map((s) => s.trim().toUpperCase()).filter(Boolean))];
}
