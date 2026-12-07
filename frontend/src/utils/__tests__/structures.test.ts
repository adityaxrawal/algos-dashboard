import { describe, expect, it } from "vitest";
import { payoffCurve, structurePayoffAt } from "../structures";
import { isStaleLtp } from "../timeFormat";

describe("structures helpers (PAR-5 & PAR-6)", () => {
  it("flags LTP older than 60s as stale", () => {
    const now = Date.parse("2026-12-01T10:01:05Z");
    expect(isStaleLtp("2026-12-01T10:00:00Z", now)).toBe(true);
    expect(isStaleLtp("2026-12-01T10:00:30Z", now)).toBe(false);
    expect(isStaleLtp(null, now)).toBe(false);
  });

  it("computes iron condor payoff at expiry accurately", () => {
    const legs = [
      { qty: -75, avg_price: "100", strike: 24200, option_type: "PE" as const },
      { qty: 75, avg_price: "60", strike: 24000, option_type: "PE" as const },
      { qty: -75, avg_price: "90", strike: 24800, option_type: "CE" as const },
      { qty: 75, avg_price: "50", strike: 25000, option_type: "CE" as const },
    ];
    expect(structurePayoffAt(legs, 24500)).toBeCloseTo(6000, 2); // max profit inside wings
    expect(structurePayoffAt(legs, 23900)).toBeCloseTo(-9000, 2); // max loss below put wing
    expect(structurePayoffAt(legs, 25100)).toBeCloseTo(-9000, 2); // max loss above call wing
    expect(structurePayoffAt(legs, 24120)).toBeCloseTo(0, 2); // lower breakeven
    expect(structurePayoffAt(legs, 24880)).toBeCloseTo(0, 2); // upper breakeven
    expect(payoffCurve(legs, 24500).length).toBeGreaterThan(10);
  });
});
