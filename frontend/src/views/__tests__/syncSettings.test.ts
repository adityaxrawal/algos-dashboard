import { describe, expect, it } from "vitest";
import type { DataSyncSettings } from "../../api/v1";
import { settingsDiff } from "../data/SyncSettings";

const s: DataSyncSettings = {
  enabled: false, live_capture: false, eod_ready_time: "16:15", intraday_gap_fill: false, fno_same_day: false,
  ltt_epoch: "ist_as_utc", background_rate: 3, daily_allotment: 15000, live_universe: "nifty500-pit",
  timeframes: ["daily", "5m", "1m"], backfill_cap: 50,
};

describe("settingsDiff", () => {
  it("is empty when nothing changed", () => {
    expect(settingsDiff(s, { ...s, timeframes: ["daily", "5m", "1m"] })).toEqual({});
  });
  it("sends only the changed fields, lists compared by value", () => {
    expect(settingsDiff(s, { ...s, backfill_cap: 10, timeframes: ["daily"] })).toEqual({ backfill_cap: 10, timeframes: ["daily"] });
  });
});
