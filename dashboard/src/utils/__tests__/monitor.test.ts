import { describe, expect, it } from "vitest";
import { attentionItems, buildDeploymentRows, flattenPositions, splitOrders } from "../monitor";

const NOW = Date.parse("2026-12-02T05:00:00Z");
const dep = (o: Record<string, unknown>) =>
  ({ deployment_id: "d1", strategy_id: "sma", mode: "paper", state: "running", capital: "100000", last_heartbeat_at: "2026-12-02T04:59:55Z", error: null, ...o }) as never;

describe("buildDeploymentRows", () => {
  it("orders live first, then running, then the rest; carries exact P&L and position count", () => {
    const rows = buildDeploymentRows(
      [dep({ deployment_id: "a", state: "paused" }), dep({ deployment_id: "b" }), dep({ deployment_id: "c", mode: "live", state: "stopped" }), dep({ deployment_id: "d", mode: "live" })],
      { b: { realized: "0.1", unrealized: "0.2" }, d: { realized: "-1", unrealized: "0" } },
      { b: [{ qty: 1, avg_price: "1" }], d: [] },
      NOW,
    );
    expect(rows.map((r) => r.id)).toEqual(["d", "c", "b", "a"]);
    expect(rows.find((r) => r.id === "b")!.pnl).toBe("0.3");
    expect(rows.find((r) => r.id === "b")!.positions).toBe(1);
    expect(rows.find((r) => r.id === "d")!.pnl).toBe("-1");
    expect(rows.find((r) => r.id === "a")!.pnl).toBeNull(); // no data → null, never a made-up 0
  });
  it("flags a stale heartbeat only for running deployments (> 15 s, as the Fleet cards do)", () => {
    const rows = buildDeploymentRows(
      [dep({ deployment_id: "ok" }), dep({ deployment_id: "old", last_heartbeat_at: "2026-12-02T04:59:00Z" }), dep({ deployment_id: "paused", state: "paused", last_heartbeat_at: "2026-12-02T04:00:00Z" })],
      {}, {}, NOW,
    );
    expect(rows.find((r) => r.id === "ok")!.stale).toBe(false);
    expect(rows.find((r) => r.id === "old")!.stale).toBe(true);
    expect(rows.find((r) => r.id === "paused")!.stale).toBe(false);
  });
});

describe("flattenPositions", () => {
  it("lists active deployments' positions biggest exposure first, with side and exact exposure", () => {
    const rows = flattenPositions(
      [dep({ deployment_id: "a", strategy_id: "s1" }), dep({ deployment_id: "b", mode: "live", strategy_id: "s2" }), dep({ deployment_id: "x", state: "stopped" })],
      {
        a: [{ symbol: "AAA", security_id: "1", product: "INTRADAY", qty: 10, avg_price: "100.5", opened_at: null, updated_at: "t" }],
        b: [{ symbol: "BBB", security_id: "2", product: "INTRADAY", qty: -5, avg_price: "500", opened_at: null, updated_at: "t" }],
        x: [{ symbol: "ZZZ", security_id: "3", product: "INTRADAY", qty: 1, avg_price: "1", opened_at: null, updated_at: "t" }],
      },
    );
    expect(rows.map((r) => r.symbol)).toEqual(["BBB", "AAA"]); // 2500 > 1005, stopped deployment excluded
    expect(rows[0]).toMatchObject({ side: "SHORT", exposure: "2500", mode: "live", strategy_id: "s2" });
    expect(rows[1]).toMatchObject({ side: "LONG", exposure: "1005" });
  });
});

describe("splitOrders", () => {
  const o = (order_id: string, state: string, updated_at: string) => ({ order_id, state, updated_at });
  it("working = not terminal; fills = filled, newest first, capped", () => {
    const { working, fills } = splitOrders(
      [o("1", "submitted", "t1"), o("2", "filled", "2026-12-02T01:00:00Z"), o("3", "filled", "2026-12-02T02:00:00Z"), o("4", "rejected", "t"), o("5", "cancelled", "t"), o("6", "partially_filled", "t")],
      2,
    );
    expect(working.map((x) => x.order_id)).toEqual(["1", "6"]);
    expect(fills.map((x) => x.order_id)).toEqual(["3", "2"]);
    expect(splitOrders([o("2", "filled", "a"), o("3", "filled", "b")], 1).fills).toHaveLength(1);
  });
});

describe("attentionItems", () => {
  it("is empty when everything is healthy", () => {
    expect(attentionItems({ rows: [], killEngaged: false, reconciliation: null, hasCredentials: true })).toEqual([]);
  });
  it("raises errored, stale, kill, broker and reconciliation problems with severity, worst first", () => {
    const rows = buildDeploymentRows(
      [dep({ deployment_id: "e", state: "errored", error: "boom" }), dep({ deployment_id: "s", last_heartbeat_at: "2026-12-02T04:50:00Z" })],
      {}, {}, NOW,
    );
    const items = attentionItems({
      rows,
      killEngaged: true,
      reconciliation: { status: "mismatch", stale: false, diffs: 2 },
      hasCredentials: false,
    });
    const kinds = items.map((i) => i.kind);
    expect(kinds).toEqual(expect.arrayContaining(["kill", "errored", "stale", "recon", "broker"]));
    expect(items[0].severity).toBe("crit");
    expect(items.every((i, idx) => idx === 0 || !(i.severity === "crit" && items[idx - 1].severity === "warn"))).toBe(true);
    expect(items.find((i) => i.kind === "errored")!.text).toContain("boom");
  });
  it("an operator-acknowledged mismatch is a warning, a pending check is a warning, a real mismatch is critical", () => {
    const k = (status: string) => attentionItems({ rows: [], killEngaged: false, reconciliation: { status, stale: false, diffs: 1 }, hasCredentials: true })[0];
    expect(k("mismatch").severity).toBe("crit");
    expect(k("acknowledged").severity).toBe("warn");
    expect(k("pending").severity).toBe("warn");
  });
  it("flags a stale reconciliation even when it matches", () => {
    const items = attentionItems({ rows: [], killEngaged: false, reconciliation: { status: "match", stale: true, diffs: 0 }, hasCredentials: true });
    expect(items.map((i) => i.kind)).toEqual(["recon"]);
    expect(items[0].severity).toBe("warn");
  });
});
