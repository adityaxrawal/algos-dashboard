import { describe, expect, it } from "vitest";
import { fromServer, sizingError, toPayload } from "../sizing";
import { DEFAULT_SIZING, SIZING_MODES } from "../sizingTypes";

describe("sizing form helpers", () => {
  it("lists the five server modes in order", () => {
    expect(SIZING_MODES.map((m) => m.id)).toEqual(["fixed_qty", "fixed_notional", "pct_equity", "vol_target", "risk_per_trade"]);
  });

  it("default form state is one unit, uncapped", () => {
    expect(toPayload(DEFAULT_SIZING)).toEqual({ mode: "fixed_qty", value: 1, max_position_pct: 100, vol_lookback: 20 });
  });

  it("converts the string form state to numbers", () => {
    expect(toPayload({ mode: "pct_equity", value: "7.5", max_position_pct: "40", vol_lookback: "30" })).toEqual({
      mode: "pct_equity", value: 7.5, max_position_pct: 40, vol_lookback: 30,
    });
  });

  it("validates like the server", () => {
    expect(sizingError({ ...DEFAULT_SIZING, value: "0" })).toBeNull(); // fixed_qty 0 is allowed (no entries)
    expect(sizingError({ ...DEFAULT_SIZING, mode: "pct_equity", value: "0" })).toMatch(/> 0/);
    expect(sizingError({ ...DEFAULT_SIZING, mode: "pct_equity", value: "150" })).toMatch(/100/);
    expect(sizingError({ ...DEFAULT_SIZING, mode: "risk_per_trade", value: "101" })).toMatch(/100/);
    expect(sizingError({ ...DEFAULT_SIZING, max_position_pct: "0" })).toMatch(/cap/i);
    expect(sizingError({ ...DEFAULT_SIZING, vol_lookback: "1" })).toMatch(/lookback/i);
    expect(sizingError({ ...DEFAULT_SIZING, value: "abc" })).toMatch(/number/i);
    expect(sizingError({ mode: "vol_target", value: "10", max_position_pct: "100", vol_lookback: "20" })).toBeNull();
  });

  it("round-trips a stored server config into form state", () => {
    const form = fromServer({ mode: "risk_per_trade", value: 0.5, max_position_pct: 25, vol_lookback: 20 });
    expect(form).toEqual({ mode: "risk_per_trade", value: "0.5", max_position_pct: "25", vol_lookback: "20" });
    expect(fromServer(undefined)).toEqual(DEFAULT_SIZING);
  });
});
