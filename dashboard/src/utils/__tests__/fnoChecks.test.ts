import { describe, expect, it } from "vitest";
import { checkTone, spreadAge, spreadRows } from "../fnoChecks";

const b = (m: number) => ({ n: 1, median_ticks: m, p75_ticks: m, max_ticks: m });

describe("fno checks helpers", () => {
  it("tones: only a clean pass is green; failures are red; never-run is muted", () => {
    expect([checkTone("pass"), checkTone("warn"), checkTone("partial"), checkTone("fail"), checkTone("unreadable"), checkTone("none")]).toEqual([
      "pos", "amber", "amber", "neg", "neg", "muted",
    ]);
  });
  it("spread rows run ITM → ATM → OTM with ALL last", () => {
    const rows = spreadRows({ all: b(1), "2": b(2), "-1": b(3), "0": b(4) });
    expect(rows.map((r) => r.label)).toEqual(["ITM -1", "ATM", "OTM +2", "ALL"]);
  });
  it("a measurement older than 30 days is stale", () => {
    expect(spreadAge(0)).toEqual({ text: "measured today", stale: false });
    expect(spreadAge(1).text).toBe("measured 1 day ago");
    expect(spreadAge(31).stale).toBe(true);
  });
});
