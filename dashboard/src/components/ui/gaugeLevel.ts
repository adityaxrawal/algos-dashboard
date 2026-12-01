import { toScaled } from "../../utils/decimal";

export type HeadroomLevel = "none" | "ok" | "warn" | "crit";

/** Used-vs-limit for the risk gauges: amber from 80 %, red at the limit. A missing/zero limit means "unlimited". */
export function headroom(used: string | null | undefined, limit: string | null | undefined): { pct: number; level: HeadroomLevel } {
  const u = toScaled(used);
  const l = toScaled(limit);
  if (u === null || l === null || l <= 0n) return { pct: 0, level: "none" };
  const absU = u < 0n ? -u : u;
  const ratio = Number((absU * 10000n) / l) / 100; // 2 dp percentage, display only
  const pct = Math.min(100, Math.max(0, ratio));
  const level: HeadroomLevel = ratio >= 100 ? "crit" : ratio >= 80 ? "warn" : "ok";
  return { pct, level };
}
