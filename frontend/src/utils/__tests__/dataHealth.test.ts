import { describe, expect, it } from "vitest";
import type { DataHealth, DatasetHealth } from "../../api/v1";
import { hasDrilldown, lagText, tokenLeft, topBarHealth, universeLabel } from "../dataHealth";
import { statusTone } from "../dataHealthDisplay";

const health = (red: string[], amber: string[] = []) =>
  ({
    summary: {
      status: red.length ? "red" : amber.length ? "amber" : "green",
      red,
      amber,
    },
  }) as unknown as DataHealth;

describe("topBarHealth", () => {
  it("is green only when nothing monitored is red or amber", () => {
    expect(topBarHealth(health([]))).toMatchObject({
      tone: "pos",
      label: "DATA OK",
    });
  });
  it("turns amber (not alarm-red) when anything is red, and says how many", () => {
    const t = topBarHealth(health(["bhavcopy", "nightly"]));
    expect(t.tone).toBe("amber");
    expect(t.label).toBe("DATA 2 STALE");
    expect(t.title).toContain("nightly");
  });
  it("one day behind is amber too", () => {
    expect(topBarHealth(health([], ["dhan_daily"]))).toMatchObject({
      tone: "amber",
      label: "DATA 1 DAY BEHIND",
    });
  });
  it("names the holiday calendar instead of a lag when only it warns", () => {
    expect(topBarHealth(health([], ["calendar"]))).toMatchObject({ tone: "amber", label: "CALENDAR ENDS SOON" });
    expect(topBarHealth(health(["calendar"]))).toMatchObject({ tone: "amber", label: "CALENDAR ENDED" });
    expect(topBarHealth(health([], ["calendar", "dhan_daily"])).label).toBe("DATA 1 DAY BEHIND");
  });
  it("is muted while the data is unavailable", () => {
    expect(topBarHealth(undefined).tone).toBe("muted");
  });
});

describe("row helpers", () => {
  it("lagText", () => {
    expect(lagText({ lag_days: 0, status: "green" })).toBe("current");
    expect(lagText({ lag_days: 1, status: "amber" })).toBe(
      "1 trading day behind",
    );
    expect(lagText({ lag_days: 3, status: "red" })).toBe(
      "3 trading days behind",
    );
    expect(lagText({ lag_days: null, status: "missing" })).toBe("—");
    expect(lagText({ lag_days: null, status: "amber", days_left: 22 })).toBe("ends in 22 days");
    expect(lagText({ lag_days: null, status: "amber", days_left: 1 })).toBe("ends in 1 day");
    expect(lagText({ lag_days: null, status: "red", days_left: -2 })).toBe("ended 2 days ago");
  });
  it("statusTone", () => {
    expect([
      statusTone("green"),
      statusTone("amber"),
      statusTone("red"),
      statusTone("missing"),
    ]).toEqual(["pos", "amber", "neg", "muted"]);
  });
  it("tokenLeft", () => {
    expect(tokenLeft(null)).toBe("unknown");
    expect(tokenLeft(-1)).toBe("expired");
    expect(tokenLeft(5.5)).toBe("5.5h left");
    expect(tokenLeft(53)).toBe("2d 5h left");
  });
  it("only NSE archive datasets drill down", () => {
    const d = (id: string, group: string) => ({ id, group }) as DatasetHealth;
    expect(hasDrilldown(d("bhavcopy", "NSE"))).toBe(true);
    expect(hasDrilldown(d("press_releases", "NSE"))).toBe(false);
    expect(hasDrilldown(d("dhan_daily", "Dhan"))).toBe(false);
  });
});

describe("universeLabel", () => {
  const row = (id: string, rows: number | null) => ({ id, rows }) as unknown as DatasetHealth;
  it("counts members on the universe's last day", () => {
    expect(universeLabel(row("universe_nifty500-pit", 501))).toBe("501 members on the last day · rebuilt nightly");
  });
  it("is null for rows that are not universes", () => {
    expect(universeLabel(row("bhavcopy", 10))).toBeNull();
  });
});
