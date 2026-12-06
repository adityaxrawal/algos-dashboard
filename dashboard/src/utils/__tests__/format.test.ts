import { describe, expect, it } from "vitest";
import { fmtINR, fmtNum } from "../format";
import { fmtAge, getISTClock } from "../timeFormat";

describe("fmtINR", () => {
  it("formats Indian numbering with rupee sign and handles negatives/nulls", () => {
    expect(fmtINR(100000)).toBe("₹1,00,000");
    expect(fmtINR(-1234.5, 2)).toBe("-₹1,234.50");
    expect(fmtINR(null)).toBe("—");
    expect(fmtINR(undefined)).toBe("—");
    expect(fmtINR(Number.NaN)).toBe("—");
  });
});

describe("fmtNum", () => {
  it("formats numbers with Indian grouping and handles invalid values", () => {
    expect(fmtNum(12345.678, 2)).toBe("12,345.68");
    expect(fmtNum(null)).toBe("—");
    expect(fmtNum(Infinity)).toBe("—");
  });
});

describe("fmtAge", () => {
  it("formats relative age buckets and handles invalid timestamps", () => {
    const now = Date.now();
    expect(fmtAge(null)).toBe("—");
    expect(fmtAge("not-a-date")).toBe("—");
    expect(fmtAge(new Date(now - 10_000).toISOString())).toMatch(/^\d+s$/);
    expect(fmtAge(new Date(now - 5 * 60_000).toISOString())).toBe("5m");
    expect(fmtAge(new Date(now - 3 * 3600_000).toISOString())).toBe("3h");
    expect(fmtAge(new Date(now - 2 * 86400_000).toISOString())).toBe("2d");
  });
});

describe("getISTClock", () => {
  it("returns phase PRE-OPEN, LIVE, SQUARE-OFF, and CLOSED accurately", () => {
    // Wednesday 2026-12-02:
    // 09:05 IST = 03:35 UTC -> PRE-OPEN
    expect(getISTClock(Date.parse("2026-12-02T03:35:00Z")).phase).toBe("PRE-OPEN");
    // 10:00 IST = 04:30 UTC -> LIVE
    expect(getISTClock(Date.parse("2026-12-02T04:30:00Z")).phase).toBe("LIVE");
    // 15:15 IST = 09:45 UTC -> SQUARE-OFF
    expect(getISTClock(Date.parse("2026-12-02T09:45:00Z")).phase).toBe("SQUARE-OFF");
    // 16:00 IST = 10:30 UTC -> CLOSED
    expect(getISTClock(Date.parse("2026-12-02T10:30:00Z")).phase).toBe("CLOSED");
    // Sunday 2026-12-06 10:00 IST -> CLOSED
    expect(getISTClock(Date.parse("2026-12-06T04:30:00Z")).phase).toBe("CLOSED");
  });
});
