import { useEffect } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import type { DeploymentOrder, DeploymentPosition, DeploymentV1, Page, PnlResp } from "../api/v1";
import { StreamClient, type Frame } from "../api/stream";
import { useTerminalStore } from "../store/terminalStore";

/** Query keys shared by the pages and the stream so frames patch exactly what is on screen. */
export const depKeys = {
  list: ["v1", "deployments"] as const,
  positions: (id: string) => ["v1", "dep", id, "positions"] as const,
  pnl: (id: string) => ["v1", "dep", id, "pnl"] as const,
  orders: (id: string) => ["v1", "dep", id, "orders"] as const,
  logs: (id: string) => ["v1", "dep", id, "logs"] as const,
  risk: ["v1", "risk"] as const,
};

function payload(frame: Frame): Record<string, unknown> {
  // delta frames wrap the telemetry message: data = { type, data: {…payload} }
  return (frame.type === "delta" ? (frame.data as { data?: Record<string, unknown> }).data : frame.data) ?? {};
}

export function applyFrame(qc: QueryClient, frame: Frame): void {
  const d = payload(frame);
  if (frame.channel === "jobs") {
    void qc.invalidateQueries({ queryKey: ["v1", "jobs"] }); // JobsPanel refetches; frames just make it prompt
    return;
  }
  if (frame.channel === "system") return; // surfaced in the System view via the store (see useDeploymentStream)
  if (frame.type === "snapshot") {
    if (frame.channel === "deployment") {
      qc.setQueryData<Page<DeploymentV1>>(depKeys.list, (old) => ({
        items: (d.items as DeploymentV1[]) ?? [],
        next_cursor: old?.next_cursor ?? null,
        has_more: old?.has_more ?? false,
      }));
    } else if (frame.channel === "positions") {
      const by = (d.by_deployment ?? {}) as Record<string, DeploymentPosition[]>;
      for (const [id, items] of Object.entries(by)) {
        qc.setQueryData<Page<DeploymentPosition>>(depKeys.positions(id), { items, next_cursor: null, has_more: false });
      }
    } else if (frame.channel === "pnl" || frame.channel === "orders") {
      void qc.invalidateQueries({ queryKey: ["v1", "dep"] });
    }
    return;
  }
  const id = d.deployment_id as string | undefined;
  if (frame.channel === "deployment" && d.deployment) {
    const dep = d.deployment as DeploymentV1;
    qc.setQueryData<Page<DeploymentV1>>(depKeys.list, (old) => {
      const items = old?.items ?? [];
      const i = items.findIndex((x) => x.deployment_id === dep.deployment_id);
      const next = i >= 0 ? items.map((x, j) => (j === i ? dep : x)) : [dep, ...items];
      return { items: next, next_cursor: old?.next_cursor ?? null, has_more: old?.has_more ?? false };
    });
    void qc.invalidateQueries({ queryKey: depKeys.risk });
  } else if (frame.channel === "positions" && id) {
    // state-based: the delta carries the full list, so replace
    qc.setQueryData<Page<DeploymentPosition>>(depKeys.positions(id), {
      items: (d.positions as DeploymentPosition[]) ?? [],
      next_cursor: null,
      has_more: false,
    });
  } else if (frame.channel === "pnl" && id) {
    qc.setQueryData<PnlResp>(depKeys.pnl(id), (old) =>
      old
        ? {
            ...old,
            realized: String(d.realized),
            unrealized: String(d.unrealized),
            equity: String(d.equity),
            series: [
              ...old.series.slice(-499),
              { ts: String(d.ts), realized: String(d.realized), unrealized: String(d.unrealized), equity: String(d.equity) },
            ],
          }
        : old,
    );
  } else if (frame.channel === "orders" && id) {
    const o = d.order as Partial<DeploymentOrder> | undefined;
    if (o?.order_id) {
      qc.setQueryData<Page<DeploymentOrder>>(depKeys.orders(id), (old) => {
        if (!old) return old;
        const i = old.items.findIndex((x) => x.order_id === o.order_id);
        const items = i >= 0 ? old.items.map((x, j) => (j === i ? { ...x, ...o } : x)) : old.items;
        return { ...old, items };
      });
      void qc.invalidateQueries({ queryKey: depKeys.orders(id) }); // fills/costs come from REST
    }
  }
}

/** Mounts the RT-01 connection once (App level) and keeps TanStack Query caches in sync. */
export function useDeploymentStream(): void {
  const qc = useQueryClient();
  const setStreamConnected = useTerminalStore((s) => s.setStreamConnected);
  const pushSystemEvent = useTerminalStore((s) => s.pushSystemEvent);
  const setStreamSeq = useTerminalStore((s) => s.setStreamSeq);
  useEffect(() => {
    const client = new StreamClient({
      channels: ["deployment", "positions", "pnl", "orders", "jobs", "system"],
      onFrame: (f) => {
        applyFrame(qc, f);
        if (f.channel === "system" && f.type === "delta") pushSystemEvent(f as unknown as Parameters<typeof pushSystemEvent>[0]);
        setStreamSeq(client.state.lastSeq);
      },
      onStatus: (up) => {
        setStreamConnected(up);
        if (up) void qc.invalidateQueries({ queryKey: ["v1", "dep"] }); // reconnect: reconcile with REST
      },
    });
    client.start();
    return () => client.stop();
  }, [qc, setStreamConnected, pushSystemEvent, setStreamSeq]);
}
