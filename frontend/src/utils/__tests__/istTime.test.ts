import { describe, expect, it } from "vitest";
import { fmtIstDateTime, fmtIstTime, istDate, istDateDaysAgo } from "../istTime";

describe("fmtIstTime (API is UTC, display is IST)", () => {
  it("converts UTC to IST HH:MM:SS", () => {
    expect(fmtIstTime("2026-12-02T04:00:00Z")).toBe("09:30:00");
    expect(fmtIstTime("2026-12-02T18:29:59Z")).toBe("23:59:59");
    expect(fmtIstTime("2026-12-02T18:30:00Z")).toBe("00:00:00");
  });
  it("dashes for missing or invalid", () => {
    expect(fmtIstTime(null)).toBe("—");
    expect(fmtIstTime("nope")).toBe("—");
  });
});

describe("istDate (the trading day, not the UTC day)", () => {
  it("rolls over at IST midnight (18:30 UTC), not UTC midnight", () => {
    expect(istDate(Date.parse("2026-12-02T18:29:59Z"))).toBe("2026-12-02");
    expect(istDate(Date.parse("2026-12-02T18:30:00Z"))).toBe("2026-12-03");
    expect(istDate(Date.parse("2026-12-02T00:05:00Z"))).toBe("2026-12-02");
  });
  it("before 05:30 IST the UTC date is still yesterday — the IST date is not", () => {
    const t = Date.parse("2026-12-02T22:00:00Z"); // 03:30 IST on the 3rd
    expect(new Date(t).toISOString().slice(0, 10)).toBe("2026-12-02");
    expect(istDate(t)).toBe("2026-12-03");
  });
});

describe("F6 dates in IST (M33.8)", () => {
  const at = Date.parse("2026-12-10T19:00:00Z"); // 00:30 IST on the 11th; the UTC date is still the 10th
  it("the default ingest window ends on the IST date, not the UTC one", () => {
    expect(new Date(at).toISOString().slice(0, 10)).toBe("2026-12-10");
    expect(istDateDaysAgo(0, at)).toBe("2026-12-11");
    expect(istDateDaysAgo(30, at)).toBe("2026-11-11");
  });
  it("one date-time formatter for the panels", () => {
    expect(fmtIstDateTime("2026-12-10T19:00:00Z")).toBe("11/12/2026 00:30:00");
    expect(fmtIstDateTime(null)).toBe("—");
    expect(fmtIstDateTime("bad")).toBe("—");
  });
});
