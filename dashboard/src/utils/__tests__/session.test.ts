import { describe, expect, it } from "vitest";
import { istDate } from "../istTime";
import { marketSessions } from "../session";
import type { CalendarDay } from "../sessionTypes";

// IST = UTC+5:30. Wednesday 2026-12-02.
const ist = (hhmm: string, day = "2026-12-02") => new Date(`${day}T${hhmm}:00+05:30`).getTime();

describe("marketSessions (NSE only)", () => {
  it("equity: pre-open 09:00–09:15, open to 15:30, closed outside", () => {
    expect(marketSessions(ist("08:00")).find((s) => s.id === "EQ")!.state).toBe("CLOSED");
    expect(marketSessions(ist("09:05")).find((s) => s.id === "EQ")!.state).toBe("PRE-OPEN");
    expect(marketSessions(ist("10:00")).find((s) => s.id === "EQ")!.state).toBe("OPEN");
    expect(marketSessions(ist("15:29")).find((s) => s.id === "EQ")!.state).toBe("OPEN");
    expect(marketSessions(ist("15:30")).find((s) => s.id === "EQ")!.state).toBe("CLOSED");
  });
  it("derivatives close at 15:30 as well", () => {
    expect(marketSessions(ist("12:00")).find((s) => s.id === "FNO")!.state).toBe("OPEN");
  });
  it("reports minutes until the next change", () => {
    const eq = marketSessions(ist("15:00")).find((s) => s.id === "EQ")!;
    expect(eq.minutesToChange).toBe(30);
    expect(eq.next).toBe("CLOSE");
    const pre = marketSessions(ist("08:30")).find((s) => s.id === "EQ")!;
    expect(pre.minutesToChange).toBe(30); // → pre-open at 09:00
    expect(pre.next).toBe("PRE-OPEN");
  });
  it("weekends are closed all day", () => {
    expect(marketSessions(ist("11:00", "2026-12-05")).every((s) => s.state === "CLOSED")).toBe(true);
  });
});

const day = (o: Partial<CalendarDay>): CalendarDay => ({
  date: "2026-12-02", is_trading_day: true, special: false, reason: "Regular", pre_open: "09:00", open: "09:15", close: "15:30", ...o,
});

describe("marketSessions with the server calendar", () => {
  it("a holiday is closed even at midday on a weekday", () => {
    const h = day({ date: "2026-01-26", is_trading_day: false, reason: "Republic Day", pre_open: null, open: null, close: null });
    expect(marketSessions(ist("11:00", "2026-01-26"), h).every((s) => s.state === "CLOSED" && s.next === null)).toBe(true);
    // the weekday fallback would have said OPEN
    expect(marketSessions(ist("11:00", "2026-01-26")).find((s) => s.id === "EQ")!.state).toBe("OPEN");
  });
  it("a Muhurat Sunday is open inside its window and has no pre-open", () => {
    const m = day({ date: "2026-11-08", special: true, reason: "Muhurat Trading 2026", pre_open: null, open: "14:20", close: "15:30" });
    expect(marketSessions(ist("14:30", "2026-11-08"), m).find((s) => s.id === "EQ")!.state).toBe("OPEN");
    const early = marketSessions(ist("14:00", "2026-11-08"), m).find((s) => s.id === "EQ")!;
    expect(early).toMatchObject({ state: "CLOSED", next: "OPEN", minutesToChange: 20 });
    expect(marketSessions(ist("16:00", "2026-11-08"), m).every((s) => s.state === "CLOSED")).toBe(true);
  });
  it("regular calendar day behaves like the weekday rules; F&O has no pre-open", () => {
    expect(marketSessions(ist("09:05"), day({})).find((s) => s.id === "EQ")!.state).toBe("PRE-OPEN");
    expect(marketSessions(ist("09:05"), day({})).find((s) => s.id === "FNO")!.state).toBe("CLOSED");
  });
});

describe("istDate", () => {
  it("is the IST calendar day, not the UTC one", () => {
    expect(istDate(new Date("2026-12-02T20:00:00Z").getTime())).toBe("2026-12-03"); // 01:30 IST next day
    expect(istDate(new Date("2026-12-02T03:00:00Z").getTime())).toBe("2026-12-02");
  });
});
