import { describe, expect, it } from "vitest";
import { fixFor, showFix } from "../dataFix";

const at = Date.parse("2026-12-10T19:00:00Z"); // 00:30 IST on the 11th

describe("dataset -> FIX command (M33.7)", () => {
  it("NSE archives resume from their last stored day", () => {
    expect(fixFor({ id: "bhavcopy" })).toEqual({ command: "nse-fetch", fields: { datasets: ["bhavcopy"], since_last_ok: true } });
    expect(fixFor({ id: "fo_ban" })?.fields.datasets).toEqual(["fo_ban"]);
  });
  it("Dhan bar stores run one data-sync pass for their timeframe", () => {
    expect(fixFor({ id: "dhan_daily" })).toEqual({ command: "data-sync", fields: { once: true, timeframes: "daily" } });
    expect(fixFor({ id: "dhan_5m" })?.fields.timeframes).toBe("5m");
  });
  it("other datasets map to the command that refreshes them", () => {
    expect(fixFor({ id: "margins" })?.command).toBe("margins-import");
    expect(fixFor({ id: "data_backup" })).toEqual({ command: "backup", fields: { data: true } });
    expect(fixFor({ id: "reconciliation" })?.command).toBe("data-reconcile");
    expect(fixFor({ id: "universe_nifty500-pit" })).toEqual({ command: "constituents-build", fields: { index: "nifty500" } });
    expect(fixFor({ id: "fno_options" })?.fields).toEqual({ underlying: "NIFTY", dry_run: true });
  });
  it("press releases: the last 30 IST days", () => {
    expect(fixFor({ id: "press_releases" }, at)).toEqual({
      command: "constituents-scan", fields: { from_: "2026-11-11", to: "2026-12-11" },
    });
  });
  it("nothing to run for hand-kept datasets; FIX only for red or amber", () => {
    expect(fixFor({ id: "calendar" })).toBeNull();
    expect(fixFor({ id: "events" })).toBeNull();
    expect(showFix({ id: "bhavcopy", status: "red" })).toBe(true);
    expect(showFix({ id: "bhavcopy", status: "amber" })).toBe(true);
    expect(showFix({ id: "bhavcopy", status: "green" })).toBe(false);
    expect(showFix({ id: "calendar", status: "red" })).toBe(false);
  });
});
