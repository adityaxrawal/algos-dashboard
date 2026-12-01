import { describe, expect, it } from "vitest";
import { DEFAULT_FILL, fillError, fromServerFill, toFillPayload } from "../fillModel";

describe("fill model form helpers", () => {
  it("defaults mean no behaviour change", () => {
    expect(toFillPayload(DEFAULT_FILL)).toEqual({
      fill_price: "open", latency_bars: 0, spread_bps: 0, slippage_vol_mult: 0, max_participation: 0,
    });
  });

  it("shows participation as a percent but sends a fraction", () => {
    expect(toFillPayload({ ...DEFAULT_FILL, max_participation_pct: "10" }).max_participation).toBeCloseTo(0.1);
    expect(fromServerFill({ fill_price: "close", latency_bars: 1, spread_bps: 4, slippage_vol_mult: 0.2, max_participation: 0.25 }))
      .toEqual({ fill_price: "close", latency_bars: "1", spread_bps: "4", slippage_vol_mult: "0.2", max_participation_pct: "25" });
    expect(fromServerFill(undefined)).toEqual(DEFAULT_FILL);
  });

  it("validates like the server", () => {
    expect(fillError(DEFAULT_FILL)).toBeNull();
    expect(fillError({ ...DEFAULT_FILL, latency_bars: "11" })).toMatch(/latency/i);
    expect(fillError({ ...DEFAULT_FILL, latency_bars: "1.5" })).toMatch(/latency/i);
    expect(fillError({ ...DEFAULT_FILL, spread_bps: "-1" })).toMatch(/spread/i);
    expect(fillError({ ...DEFAULT_FILL, slippage_vol_mult: "11" })).toMatch(/vol/i);
    expect(fillError({ ...DEFAULT_FILL, max_participation_pct: "101" })).toMatch(/participation/i);
    expect(fillError({ ...DEFAULT_FILL, spread_bps: "abc" })).toMatch(/spread/i);
  });
});
