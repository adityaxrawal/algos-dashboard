import { describe, expect, it } from "vitest";
import { parseSymbols } from "../../utils/symbols";
import { fromServerUniverse, toUniversePayload, universeError } from "../universe";
import { DEFAULT_UNIVERSE } from "../universeTypes";

describe("universe form helpers", () => {
  it("defaults mean no restriction", () => {
    expect(toUniversePayload(DEFAULT_UNIVERSE)).toEqual({ name: null, min_adv_inr: 0, min_price: 0, adv_window: 20 });
  });

  it("converts the string form state", () => {
    expect(toUniversePayload({ name: "nifty50", min_adv_inr: "5000000", min_price: "20", adv_window: "10" }))
      .toEqual({ name: "nifty50", min_adv_inr: 5_000_000, min_price: 20, adv_window: 10 });
  });

  it("validates like the server", () => {
    expect(universeError(DEFAULT_UNIVERSE)).toBeNull();
    expect(universeError({ ...DEFAULT_UNIVERSE, min_adv_inr: "-1" })).toMatch(/turnover/i);
    expect(universeError({ ...DEFAULT_UNIVERSE, min_price: "abc" })).toMatch(/price/i);
    expect(universeError({ ...DEFAULT_UNIVERSE, adv_window: "1" })).toMatch(/window/i);
    expect(universeError({ ...DEFAULT_UNIVERSE, adv_window: "251" })).toMatch(/window/i);
    expect(universeError({ ...DEFAULT_UNIVERSE, adv_window: "2.5" })).toMatch(/window/i);
  });

  it("restores a stored config", () => {
    expect(fromServerUniverse({ name: "pit", min_adv_inr: 1e6, min_price: 0, adv_window: 30 }))
      .toEqual({ name: "pit", min_adv_inr: "1000000", min_price: "0", adv_window: "30" });
    expect(fromServerUniverse(undefined)).toEqual(DEFAULT_UNIVERSE);
    expect(fromServerUniverse({ name: null })).toEqual(DEFAULT_UNIVERSE);
  });

  it("parses symbol lists", () => {
    expect(parseSymbols(" tcs, INFY  tcs\nwipro ")).toEqual(["TCS", "INFY", "WIPRO"]);
    expect(parseSymbols("")).toEqual([]);
  });
});
