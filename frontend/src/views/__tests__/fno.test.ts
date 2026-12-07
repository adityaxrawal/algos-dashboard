import { describe, expect, it } from "vitest";
import { fromServerFno, toFnoPayload } from "../fno";
import { DEFAULT_FNO, defaultKind, type FnoForm } from "../fnoTypes";
import { fnoError } from "../fnoValidation";

const on = (over: Partial<FnoForm> = {}): FnoForm => ({ ...DEFAULT_FNO, enabled: true, underlyings: [{ symbol: "NIFTY", security_id: "13", kind: "index" }], ...over });

describe("F&O form helpers", () => {
  it("sends nothing when disabled", () => {
    expect(toFnoPayload(DEFAULT_FNO)).toBeUndefined();
    expect(fnoError(DEFAULT_FNO, "daily")).toBeNull();
  });

  it("builds the server block, leaving blank margin overrides unset (= use Settings)", () => {
    expect(toFnoPayload(on())).toEqual({
      underlyings: [{ symbol: "NIFTY", security_id: "13", kind: "index" }], options: true, futures: false, expiry_kind: "weekly",
      expiry_code: 1, offsets: 3, types: ["CE", "PE"], interval: 5, allow_shorts: true,
    });
    const o = toFnoPayload(on({ short_option_margin_pct: "20", futures_margin_pct: "10", expiry_exit_days: "2" }))!;
    expect(o.short_option_margin_pct).toBeCloseTo(0.2);
    expect(o.futures_margin_pct).toBeCloseTo(0.1);
    expect(o.expiry_exit_days).toBe(2);
    expect(o.option_spread_ticks).toBeUndefined();
    expect(toFnoPayload(on({ option_spread_ticks: "4" }))!.option_spread_ticks).toBe(4);
  });

  it("guesses the safer kind for an underlying name", () => {
    expect(defaultKind("nifty")).toBe("index");
    expect(defaultKind("BANKNIFTY")).toBe("index");
    expect(defaultKind("RELIANCE")).toBe("stock");
  });

  it("validates like the server", () => {
    expect(fnoError(on(), "5m")).toBeNull();
    expect(fnoError(on({ underlyings: [] }), "5m")).toMatch(/underlying/i);
    expect(fnoError(on({ underlyings: [{ symbol: "NIFTY", security_id: "", kind: "index" }] }), "5m")).toMatch(/security/i);
    expect(fnoError(on({ options: false, futures: false }), "5m")).toMatch(/options or futures/i);
    expect(fnoError(on({ offsets: "11" }), "5m")).toMatch(/offsets/i);
    expect(fnoError(on({ types: [] }), "5m")).toMatch(/CE or PE/i);
    expect(fnoError(on({ interval: "7" }), "5m")).toMatch(/interval/i);
    expect(fnoError(on({ short_option_margin_pct: "0" }), "5m")).toMatch(/margin/i);
    expect(fnoError(on({ short_option_margin_pct: "150" }), "5m")).toMatch(/margin/i);
    expect(fnoError(on({ expiry_exit_days: "11" }), "5m")).toMatch(/exit/i);
    expect(fnoError(on({ options: false, futures: true }), "5m")).toMatch(/futures.*daily/i);
    expect(fnoError(on({ options: false, futures: true }), "daily")).toBeNull();
    expect(fnoError(on({ futures: true }), "5m")).toMatch(/separately/i);
    expect(fnoError(on({ interval: "15" }), "5m")).toMatch(/timeframe/i);
    expect(fnoError(on({ option_spread_ticks: "101" }), "5m")).toMatch(/spread/i);
    expect(fnoError(on({ option_spread_ticks: "1.5" }), "5m")).toMatch(/spread/i);
    expect(fnoError(on({ option_spread_ticks: "0" }), "5m")).toBeNull();
  });

  it("restores a stored block", () => {
    const f = fromServerFno({
      underlyings: [{ symbol: "RELIANCE", security_id: "2885", kind: "stock" }], options: false, futures: true, expiry_kind: "monthly",
      expiry_code: 2, offsets: 2, types: ["CE"], interval: 15, allow_shorts: false, short_option_margin_pct: 0.2, futures_margin_pct: 0.1, expiry_exit_days: 2, index_expiry_exit_days: 0,
      option_spread_ticks: 3,
    });
    expect(f.option_spread_ticks).toBe("3");
    expect(f.enabled).toBe(true);
    expect(f.short_option_margin_pct).toBe("20");
    expect(f.allow_shorts).toBe(false);
    expect(fromServerFno(undefined)).toEqual(DEFAULT_FNO);
    expect(fromServerFno({} as never)).toEqual(DEFAULT_FNO);
  });
});
