/** Universe + liquidity form state shared by the Backtest Lab and Research (server: services/backtest.normalise_universe). */

import { DEFAULT_UNIVERSE, type UniverseForm, type UniversePayload } from "./universeTypes";

export function toUniversePayload(f: UniverseForm): UniversePayload {
  return {
    name: f.name || null,
    min_adv_inr: Number(f.min_adv_inr),
    min_price: Number(f.min_price),
    adv_window: Number(f.adv_window),
  };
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

const UNIVERSE_CHECKS: [(f: UniverseForm) => boolean, string][] = [
  [(f) => !(num(f.min_adv_inr) >= 0), "Min turnover must be a number ≥ 0"],
  [(f) => !(num(f.min_price) >= 0), "Min price must be a number ≥ 0"],
  [(f) => { const w = num(f.adv_window); return !(Number.isInteger(w) && w >= 2 && w <= 250); }, "Liquidity window must be a whole number of days, 2–250"],
];

export function universeError(f: UniverseForm): string | null {
  return UNIVERSE_CHECKS.find(([fail]) => fail(f))?.[1] ?? null;
}
