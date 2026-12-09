import { describe, expect, it } from "vitest";
import type { LiveBar, SyncStatus } from "../../api/v1";
import { mergeLiveBars, syncChip, tokenBlocked } from "../dataSync";

const base = (over: Partial<SyncStatus> = {}): SyncStatus =>
  ({
    state: "current", enabled: true, live_capture: false, paused: false, leader: null,
    tasks: { queued: 0, leased: 0, done: 0, failed: 0, waiting_token: 0, cancelled: 0 },
    progress: { done_today: 1204, open: 2608, total: 3812 },
    budget: { used: 10, allotment: 15000, left: 14990, day: "2026-12-10" },
    cooldown_until: null, cooldown_reason: null, last_eod_date: "2026-12-09", last_universe_refresh: null, last_run: null,
    live: { running: false }, timeframes: [], rebases: [], provisional_days: [], agreement: [],
    ...over,
  }) as SyncStatus;

const live = { running: true, connected: true, instruments: 510, seen: 509, last_bar: "2026-12-10T10:42:00+05:30", feed: "connected" };

describe("syncChip", () => {
  it("shows progress and live coverage while syncing", () => {
    const c = syncChip(base({ state: "syncing", live }));
    expect(c.text).toBe("SYNC 1,204/3,812 · LIVE 509/510 · 10:42");
    expect(c.tone).toBe("cyan");
  });
  it("is green when current", () => {
    expect(syncChip(base())).toMatchObject({ tone: "pos", text: "SYNC CURRENT" });
  });
  it.each([
    ["waiting_token", "SYNC WAITING TOKEN", "neg"],
    ["budget_exhausted", "SYNC BUDGET USED 1,204/3,812", "amber"],
    ["cooldown", "SYNC COOLDOWN", "amber"],
    ["paused", "SYNC PAUSED", "amber"],
    ["off", "SYNC OFF", "muted"],
  ] as const)("%s", (state, text, tone) => {
    expect(syncChip(base({ state }))).toMatchObject({ text, tone, state });
  });
  it("names the failures in error", () => {
    const c = syncChip(base({ state: "error", tasks: { queued: 0, leased: 0, done: 5, failed: 3, waiting_token: 0, cancelled: 0 } }));
    expect(c).toMatchObject({ text: "SYNC 3 FAILED", tone: "neg" });
    expect(c.title).toMatch(/retry/);
  });
  it("a dropped live feed turns the chip amber", () => {
    const c = syncChip(base({ live: { ...live, connected: false, feed: "backoff" } }));
    expect(c.text).toBe("SYNC CURRENT · LIVE DOWN · 10:42");
    expect(c.tone).toBe("amber");
  });
  it("cooldown says until when", () => {
    expect(syncChip(base({ state: "cooldown", cooldown_until: "2026-12-10T05:00:00Z" })).title).toContain("10:30:00");
  });
  it("is muted while unavailable", () => {
    expect(syncChip(undefined)).toMatchObject({ tone: "muted", text: "SYNC —" });
  });
});

describe("mergeLiveBars", () => {
  const bar = (time: string, close: number) => ({ time, open: 1, high: 2, low: 1, close, volume: 5 });
  const lb = (time: string, provisional = true): LiveBar =>
    ({ ...bar(time, 9), source: provisional ? "ws" : "official", provisional, gap_before: false, official_failed: false });

  it("appends only provisional minutes the official store lacks, in time order", () => {
    const off = [bar("2026-12-10T03:45:00Z", 1)];
    const out = mergeLiveBars(off, [lb("2026-12-10T03:45:00Z", false), lb("2026-12-10T03:46:00Z"), lb("2026-12-10T03:44:00Z")]);
    expect(out.map((b) => [b.time, Boolean(b.provisional)])).toEqual([
      ["2026-12-10T03:44:00Z", true], ["2026-12-10T03:45:00Z", false], ["2026-12-10T03:46:00Z", true],
    ]);
  });
  it("matches minutes across time formats", () => {
    expect(mergeLiveBars([bar("2026-12-10T09:15:00+05:30", 1)], [lb("2026-12-10T03:45:00Z")])).toHaveLength(1);
  });
  it("returns the official list untouched without live bars", () => {
    const off = [bar("2026-12-10T03:45:00Z", 1)];
    expect(mergeLiveBars(off, undefined)).toBe(off);
  });
});

describe("tokenBlocked", () => {
  it("flags the sync, the live feed, or neither", () => {
    expect(tokenBlocked(base({ state: "waiting_token" }))).toEqual({ sync: true, live: false });
    expect(tokenBlocked(base({ live: { ...live, connected: false, feed: "waiting_token" } }))).toEqual({ sync: false, live: true });
    expect(syncChip(base({ live: { ...live, connected: false, feed: "waiting_token" } })).tone).toBe("neg");
    expect(tokenBlocked(base())).toBeNull();
    expect(tokenBlocked(undefined)).toBeNull();
  });
});
