import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { depKeys } from "../../hooks/depKeys";
import { applyFrame } from "../../hooks/streamCache";
import type { DeploymentPosition, Page } from "../v1";
import { StreamState, type Frame } from "../stream";

const f = (seq: number, type: Frame["type"], channel = "positions", data: Record<string, unknown> = {}): Frame => ({
  seq, type, channel, ts: "", data,
});
const delta = (seq: number, id: string, qty: number): Frame =>
  f(seq, "delta", "positions", { type: "positions", data: { deployment_id: id, positions: qty ? [{ symbol: "GOLD", qty }] : [] } });

describe("StreamState watermark rule (RT-01 client)", () => {
  it("applies fresh deltas, ignores stale/duplicate ones, resumes from the highest seq", () => {
    const s = new StreamState();
    expect(s.accept(f(5, "snapshot"))).toBe(true);
    expect(s.accept(f(6, "delta"))).toBe(true);
    expect(s.accept(f(7, "delta"))).toBe(true);
    expect(s.lastSeq).toBe(7);
    // reconnect: snapshot at 13 then replay of 8..13 and an overlapping live 14
    expect(s.accept(f(13, "snapshot"))).toBe(true);
    for (const q of [8, 9, 10, 11, 12, 13]) expect(s.accept(f(q, "delta"))).toBe(false);
    expect(s.accept(f(14, "delta"))).toBe(true);
    expect(s.accept(f(14, "delta"))).toBe(false);
    expect(s.accept(f(15, "heartbeat"))).toBe(false);
    expect(s.lastSeq).toBe(14); // heartbeats never move the resume position
  });

  it("detects an in-session sequence gap and requests resume once", () => {
    const gaps: number[] = [];
    const s = new StreamState((fromSeq) => gaps.push(fromSeq));
    expect(s.accept(f(1, "delta"))).toBe(true);
    expect(s.accept(f(2, "delta"))).toBe(true);
    expect(s.accept(f(4, "delta"))).toBe(true);
    expect(gaps).toEqual([2]);
  });

  it("ignores malformed pnl deltas without writing undefined into cache", () => {
    const qc = new QueryClient();
    qc.setQueryData(depKeys.pnl("d1"), {
      deployment_id: "d1", realized: "10.00", unrealized: "5.00", equity: "100015.00",
      today_realized: "10.00", trading_day: "2026-12-01", series: [],
    });
    applyFrame(qc, f(1, "delta", "pnl", { type: "pnl", data: { deployment_id: "d1", unrealized: "6.00" } }));
    const cached = qc.getQueryData<{ realized: string }>(depKeys.pnl("d1"));
    expect(cached?.realized).toBe("10.00");
  });
});

describe("applyFrame patches the query cache", () => {
  it("replaces positions from a state-based delta and from a snapshot", () => {
    const qc = new QueryClient();
    applyFrame(qc, f(3, "snapshot", "positions", { by_deployment: { d1: [{ symbol: "GOLD", qty: 1 }] } }));
    expect(qc.getQueryData<Page<DeploymentPosition>>(depKeys.positions("d1"))?.items[0].qty).toBe(1);
    applyFrame(qc, delta(4, "d1", 5));
    expect(qc.getQueryData<Page<DeploymentPosition>>(depKeys.positions("d1"))?.items[0].qty).toBe(5);
    applyFrame(qc, delta(5, "d1", 0));
    expect(qc.getQueryData<Page<DeploymentPosition>>(depKeys.positions("d1"))?.items).toEqual([]);
  });

  it("upserts deployments from deltas", () => {
    const qc = new QueryClient();
    const dep = (state: string) => ({ deployment_id: "d1", state });
    applyFrame(qc, f(1, "snapshot", "deployment", { items: [dep("created")] }));
    applyFrame(qc, f(2, "delta", "deployment", { type: "deployment", data: { deployment_id: "d1", deployment: dep("running") } }));
    applyFrame(qc, f(3, "delta", "deployment", { type: "deployment", data: { deployment_id: "d2", deployment: { ...dep("created"), deployment_id: "d2" } } }));
    const items = qc.getQueryData<Page<{ deployment_id: string; state: string }>>(depKeys.list)!.items;
    expect(items.find((d) => d.deployment_id === "d1")?.state).toBe("running");
    expect(items.map((d) => d.deployment_id).sort()).toEqual(["d1", "d2"]);
  });
});
