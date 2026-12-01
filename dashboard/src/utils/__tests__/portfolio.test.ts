import { describe, expect, it } from "vitest";
import { ACTIVE_STATES, aggregatePortfolio, worstHeadroom } from "../portfolio";

const dep = (id: string, mode: "paper" | "live", state = "running") => ({ deployment_id: id, mode, state }) as never;
const pnl = (realized: string, unrealized: string) => ({ realized, unrealized });
const pos = (qty: number, avg: string) => ({ qty, avg_price: avg });

describe("aggregatePortfolio", () => {
  it("sums paper and live separately with exact decimals", () => {
    const out = aggregatePortfolio(
      [dep("a", "paper"), dep("b", "paper"), dep("c", "live")],
      { a: pnl("0.1", "0.2"), b: pnl("-5", "1.25"), c: pnl("100", "-0.5") },
      { a: [pos(10, "100.5")], b: [], c: [pos(-5, "200")] },
    );
    expect(out.paper.realized).toBe("-4.9");
    expect(out.paper.unrealized).toBe("1.45");
    expect(out.paper.total).toBe("-3.45");
    expect(out.live.total).toBe("99.5");
    expect(out.paper.exposure).toBe("1005"); // 10 × 100.5
    expect(out.live.exposure).toBe("1000"); // |−5| × 200 — shorts count as exposure
    expect(out.paper.openPositions).toBe(1);
    expect(out.live.openPositions).toBe(1);
  });
  it("ignores inactive deployments and deployments whose data has not loaded", () => {
    const out = aggregatePortfolio(
      [dep("a", "paper", "stopped"), dep("b", "paper"), dep("c", "live", "created")],
      { a: pnl("999", "0"), b: undefined as never },
      { a: [pos(1, "1")], b: undefined as never },
    );
    expect(out.paper.total).toBe("0");
    expect(out.paper.openPositions).toBe(0);
    expect(out.live.total).toBe("0");
    expect(out.paper.loaded).toBe(false); // an active deployment is still missing its data
  });
  it("loaded is true when every active deployment has pnl and positions", () => {
    const out = aggregatePortfolio([dep("a", "paper")], { a: pnl("1", "1") }, { a: [] });
    expect(out.paper.loaded).toBe(true);
  });
  it("daily-loss usage = sum of the losing deployments' totals (winners do not offset losers)", () => {
    const out = aggregatePortfolio(
      [dep("a", "paper"), dep("b", "paper")],
      { a: pnl("-300", "-50"), b: pnl("500", "0") },
      { a: [], b: [] },
    );
    expect(out.dailyLoss).toBe("350");
  });
  it("covers the states in which positions can still be open", () => {
    for (const s of ["running", "paused", "pausing", "stopping", "errored"]) expect(ACTIVE_STATES).toContain(s);
    expect(ACTIVE_STATES).not.toContain("stopped");
  });
});

describe("worstHeadroom", () => {
  it("returns the highest-severity gauge and its name", () => {
    const w = worstHeadroom([
      { label: "DAILY LOSS", used: "10", limit: "100" },
      { label: "POSITIONS", used: "9", limit: "10" },
      { label: "ORDERS", used: "1", limit: "100" },
    ]);
    expect(w.level).toBe("warn");
    expect(w.label).toBe("POSITIONS");
    expect(w.pct).toBe(90);
  });
  it("is 'none' when nothing has a limit", () => {
    expect(worstHeadroom([{ label: "X", used: "1", limit: null }]).level).toBe("none");
  });
  it("crit beats warn regardless of order", () => {
    const w = worstHeadroom([
      { label: "A", used: "85", limit: "100" },
      { label: "B", used: "100", limit: "100" },
    ]);
    expect(w.level).toBe("crit");
    expect(w.label).toBe("B");
  });
});
