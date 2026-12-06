import type { StructureLeg } from "../api/v1";

/** Returns true when `ltpTs` is older than `maxAgeMs` (default 60 s). */
export function isStaleLtp(ltpTs: string | null | undefined, nowMs = Date.now(), maxAgeMs = 60_000): boolean {
  if (!ltpTs) return false;
  const ms = Date.parse(ltpTs);
  return Number.isFinite(ms) && nowMs - ms > maxAgeMs;
}

/** Payoff at expiry for a list of legs at a given spot price. */
export function structurePayoffAt(legs: Pick<StructureLeg, "qty" | "avg_price" | "strike" | "option_type">[], spot: number): number {
  let total = 0;
  for (const l of legs) {
    const avg = Number(l.avg_price);
    if (l.strike === null || !l.option_type) {
      total += l.qty * (spot - avg);
    } else if (l.option_type === "CE") {
      total += l.qty * (Math.max(spot - l.strike, 0) - avg);
    } else {
      total += l.qty * (Math.max(l.strike - spot, 0) - avg);
    }
  }
  return total;
}

/** Sample payoff curve across [minStrike * 0.96, maxStrike * 1.04] for SVG rendering. */
export function payoffCurve(
  legs: Pick<StructureLeg, "qty" | "avg_price" | "strike" | "option_type">[],
  spot: number | null,
  steps = 40,
): { x: number; y: number }[] {
  const strikes = legs.map((l) => l.strike).filter((s): s is number => s !== null);
  if (strikes.length === 0) return [];
  const lo = Math.min(...strikes, spot ?? Infinity) * 0.97;
  const hi = Math.max(...strikes, spot ?? 0) * 1.03;
  const span = Math.max(hi - lo, 1);
  const pts: { x: number; y: number }[] = [];
  for (let i = 0; i <= steps; i++) {
    const x = lo + (span * i) / steps;
    pts.push({ x, y: structurePayoffAt(legs, x) });
  }
  return pts;
}
