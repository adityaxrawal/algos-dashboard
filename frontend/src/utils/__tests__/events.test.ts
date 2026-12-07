import { describe, expect, it } from "vitest";
import { blankEvent, type EventRow } from "../eventTypes";
import { eventsDirty, mergeImported, rowProblem, sortEvents } from "../events";

const e = (date: string, type = "budget", label = "Union Budget", source = ""): EventRow => ({ date, type, label, source });

describe("events helpers", () => {
  it("sorts by date then type", () => {
    expect(sortEvents([e("2026-03-01", "fomc"), e("2026-02-01"), e("2026-03-01", "budget")]).map((r) => `${r.date}/${r.type}`)).toEqual([
      "2026-02-01/budget", "2026-03-01/budget", "2026-03-01/fomc",
    ]);
  });
  it("dirty only when content changes, not when order does", () => {
    const a = [e("2026-02-01"), e("2026-03-01", "fomc", "FOMC")];
    expect(eventsDirty(a, [a[1], a[0]])).toBe(false);
    expect(eventsDirty(a, [a[0]])).toBe(true);
    expect(eventsDirty(a, [{ ...a[0], label: "Budget" }, a[1]])).toBe(true);
  });
  it("import adds new rows and overwrites the same date+type instead of duplicating", () => {
    const m = mergeImported([e("2026-02-01"), e("2026-03-18", "fomc", "FOMC")], [e("2026-02-01", "budget", "Union Budget 2026"), e("2026-04-08", "rbi_policy", "RBI Policy")]);
    expect(m.map((r) => r.date)).toEqual(["2026-02-01", "2026-03-18", "2026-04-08"]);
    expect(m[0].label).toBe("Union Budget 2026");
  });
  it("rowProblem mirrors the server rules so the user sees it before saving", () => {
    expect(rowProblem(e("2026-02-01"), [e("2026-02-01")], 0)).toBeNull();
    expect(rowProblem(e("2026-2-1"), [], 0)).toContain("date");
    expect(rowProblem(e("2026-02-01", "budget", " "), [], 0)).toContain("label");
    expect(rowProblem(e("2026-02-01", "budget", "x", "ftp://x"), [], 0)).toContain("link");
    expect(rowProblem(e("2026-02-01"), [e("2026-02-01"), e("2026-02-01")], 1)).toContain("duplicate");
  });
  it("blankEvent starts on a fixed type", () => {
    expect(blankEvent().type).toBe("other");
  });
});
