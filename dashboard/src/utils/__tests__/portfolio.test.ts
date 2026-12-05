import { describe, expect, it } from "vitest";
import { ACTIVE_STATES, aggregatePortfolio, buildGauges, isActiveState, worstHeadroom } from "../portfolio";

const dep = (id: string, mode: "paper" | "live", state = "running") => ({ deployment_id: id, mode, state }) as never;
const pnl = (realized: string, unrealized: string, today_realized = "0") => ({ realized, unrealized, today_realized });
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
  it("totals today's P&L (today realized + current unrealized) separately from lifetime", () => {
    const out = aggregatePortfolio(
      [dep("a", "paper"), dep("b", "paper"), dep("c", "live")],
      { a: pnl("-8000", "0", "0"), b: pnl("500", "-50", "-120"), c: pnl("10", "5", "10") },
      { a: [], b: [], c: [] },
    );
    expect(out.paper.total).toBe("-7550"); // lifetime
    expect(out.paper.todayRealized).toBe("-120");
    expect(out.paper.todayTotal).toBe("-170"); // today: -120 realized, -50 unrealized
    expect(out.live.todayTotal).toBe("15");
  });
  it("covers every state in which positions or P&L can matter, including errored and preflight", () => {
    for (const s of ["preflight", "running", "paused", "pausing", "stopping", "errored"]) expect(ACTIVE_STATES).toContain(s);
    for (const s of ["stopped", "created", "failed"]) expect(isActiveState(s)).toBe(false);
  });
  it("an errored deployment counts toward the portfolio (it can hold an orphaned position)", () => {
    const out = aggregatePortfolio([dep("e", "live", "errored")], { e: pnl("0", "-30", "0") }, { e: [pos(1, "10")] });
    expect(out.live.deployments).toBe(1);
    expect(out.live.openPositions).toBe(1);
  });
});

describe("buildGauges", () => {
  const lim = { max_daily_loss: "10000", max_open_positions: "5", max_orders_per_day: "300" } as never;
  it("DAILY LOSS uses the server's worst-loss figure, never a browser-side sum", () => {
    const g = buildGauges({ limits: lim, dailyLoss: "8200.00", openPositions: 2, ordersToday: 4 });
    expect(g[0]).toMatchObject({ label: "DAILY LOSS", used: "8200.00", limit: "10000", unit: "inr" });
    expect(g[2]).toMatchObject({ label: "ORDERS TODAY", used: "4", limit: "300" });
  });
  it("shows no usage (not a made-up 0) until the server figure has loaded", () => {
    const g = buildGauges({ limits: lim, dailyLoss: undefined, openPositions: 0, ordersToday: undefined });
    expect(g[0].used).toBeUndefined();
    expect(g[2].used).toBeUndefined();
  });
  it("250 orders today shows 250 (not the 200-row page cap)", () => {
    expect(buildGauges({ limits: lim, dailyLoss: "0", openPositions: 0, ordersToday: 250 })[2].used).toBe("250");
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
