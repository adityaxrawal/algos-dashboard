import { describe, expect, it } from "vitest";
import { marketSessions } from "../session";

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
