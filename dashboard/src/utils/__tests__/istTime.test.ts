import { describe, expect, it } from "vitest";
import { fmtIstTime } from "../istTime";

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
