import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import type { Frame } from "../../api/stream";
import { depKeys } from "../depKeys";
import { applyFrame, isSyncFrame, onStreamStatus } from "../streamCache";

const dep = (id: string, state = "running") => ({ deployment_id: id, state });
const pos = (symbol: string) => ({ symbol, qty: 1, avg_price: "1", product: "I", opened_at: null, updated_at: "" }) as never;
const snap = (channel: string, data: Record<string, unknown>): Frame => ({ seq: 1, channel, ts: "", type: "snapshot", data });
const page = <T,>(items: T[]) => ({ items, next_cursor: null, has_more: false });

describe("positions snapshot (BUG-3)", () => {
  it("invalidates cached positions of deployments the snapshot no longer lists, keeps the ones it does", () => {
    const qc = new QueryClient();
    qc.setQueryData(depKeys.positions("a"), page([pos("OLD")]));
    qc.setQueryData(depKeys.positions("b"), page([pos("GONE")]));
    applyFrame(qc, snap("positions", { by_deployment: { a: [pos("NEW")] } }));
    expect(qc.getQueryData<{ items: { symbol: string }[] }>(depKeys.positions("a"))!.items[0].symbol).toBe("NEW");
    expect(qc.getQueryState(depKeys.positions("a"))!.isInvalidated).toBe(false);
    expect(qc.getQueryState(depKeys.positions("b"))!.isInvalidated).toBe(true); // refetched from REST, not trusted
  });
  it("a reconnect re-reads every deployment query from REST", () => {
    const qc = new QueryClient();
    qc.setQueryData(depKeys.positions("a"), page([pos("X")]));
    qc.setQueryData(depKeys.pnl("a"), { realized: "0" });
    onStreamStatus(qc, true);
    expect(qc.getQueryState(depKeys.positions("a"))!.isInvalidated).toBe(true);
    expect(qc.getQueryState(depKeys.pnl("a"))!.isInvalidated).toBe(true);
  });
  it("going down changes nothing", () => {
    const qc = new QueryClient();
    qc.setQueryData(depKeys.positions("a"), page([pos("X")]));
    onStreamStatus(qc, false);
    expect(qc.getQueryState(depKeys.positions("a"))!.isInvalidated).toBe(false);
  });
});

describe("deployment snapshot (BUG-4)", () => {
  const ids = (qc: QueryClient) => qc.getQueryData<{ items: { deployment_id: string }[] }>(depKeys.list)!.items.map((d) => d.deployment_id);
  it("merges into the cached list instead of replacing it, so rows beyond the snapshot survive", () => {
    const qc = new QueryClient();
    qc.setQueryData(depKeys.list, { items: [dep("a"), dep("b"), dep("c", "stopped")], next_cursor: null, has_more: false });
    applyFrame(qc, snap("deployment", { items: [{ ...dep("a"), state: "paused" }, dep("n")], complete: false }));
    expect(ids(qc).sort()).toEqual(["a", "b", "c", "n"]);
    expect(qc.getQueryData<{ items: { deployment_id: string; state: string }[] }>(depKeys.list)!.items.find((d) => d.deployment_id === "a")!.state).toBe("paused");
  });
  it("an incomplete snapshot also triggers a refetch of the list", () => {
    const qc = new QueryClient();
    qc.setQueryData(depKeys.list, page([dep("a")]));
    applyFrame(qc, snap("deployment", { items: [dep("a")], complete: false }));
    expect(qc.getQueryState(depKeys.list)!.isInvalidated).toBe(true);
    const qc2 = new QueryClient();
    qc2.setQueryData(depKeys.list, page([dep("a")]));
    applyFrame(qc2, snap("deployment", { items: [dep("a")], complete: true }));
    expect(qc2.getQueryState(depKeys.list)!.isInvalidated).toBe(false);
  });
  it("works when nothing is cached yet", () => {
    const qc = new QueryClient();
    applyFrame(qc, snap("deployment", { items: [dep("a")], complete: true }));
    expect(ids(qc)).toEqual(["a"]);
  });
});

describe("pnl delta", () => {
  it("keeps today's realized in step with the stream", () => {
    const qc = new QueryClient();
    qc.setQueryData(depKeys.pnl("a"), { deployment_id: "a", realized: "0", unrealized: "0", today_realized: "0", trading_day: "d", equity: "1", series: [] });
    const f: Frame = { seq: 2, channel: "pnl", ts: "", type: "delta", data: { data: { deployment_id: "a", realized: "-9", unrealized: "1", equity: "5", today_realized: "-4", ts: "t" } } };
    applyFrame(qc, f);
    expect(qc.getQueryData<{ today_realized: string; realized: string }>(depKeys.pnl("a"))).toMatchObject({ realized: "-9", today_realized: "-4" });
  });
});

describe("data sync frames (M32.26/27)", () => {
  const delta = (channel: string, type: string): Frame => ({ seq: 2, channel, ts: "", type: "delta", data: { type, data: {} } });
  it("sync progress and market summaries refresh the sync status, alerts do not", () => {
    for (const f of [delta("system", "data_sync"), delta("market", "live_capture"), snap("system", { data_sync: {} })]) {
      const qc = new QueryClient();
      qc.setQueryData(["v1", "data-sync"], { state: "current" });
      applyFrame(qc, f);
      expect(qc.getQueryState(["v1", "data-sync"])!.isInvalidated).toBe(true);
    }
    const qc = new QueryClient();
    qc.setQueryData(["v1", "data-sync"], { state: "current" });
    applyFrame(qc, delta("system", "alert"));
    expect(qc.getQueryState(["v1", "data-sync"])!.isInvalidated).toBe(false);
  });
  it("only alerts count as system events", () => {
    expect(isSyncFrame(delta("system", "data_sync"))).toBe(true);
    expect(isSyncFrame(delta("system", "alert"))).toBe(false);
  });
});
