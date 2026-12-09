import type { QueryClient } from "@tanstack/react-query";
import type { Frame } from "../api/stream";
import type { DeploymentOrder, DeploymentPosition, DeploymentV1, Page, PnlResp } from "../api/v1";
import { depKeys } from "./depKeys";

function payload(frame: Frame): Record<string, unknown> {
  // delta frames wrap the telemetry message: data = { type, data: {…payload} }
  return (frame.type === "delta" ? (frame.data as { data?: Record<string, unknown> }).data : frame.data) ?? {};
}

function applyDeploymentSnapshot(qc: QueryClient, d: Record<string, unknown>): void {
  // Merge, never replace: the snapshot is the streamed-state rows plus a recent page, the cache may hold more.
  const incoming = (d.items as DeploymentV1[]) ?? [];
  qc.setQueryData<Page<DeploymentV1>>(depKeys.list, (old) => {
    const fresh = new Set(incoming.map((x) => x.deployment_id));
    const kept = (old?.items ?? []).filter((x) => !fresh.has(x.deployment_id));
    return { items: [...incoming, ...kept], next_cursor: old?.next_cursor ?? null, has_more: old?.has_more ?? false };
  });
  if (d.complete === false) void qc.invalidateQueries({ queryKey: depKeys.list });
}

function applyPositionsSnapshot(qc: QueryClient, d: Record<string, unknown>): void {
  const by = (d.by_deployment ?? {}) as Record<string, DeploymentPosition[]>;
  for (const [id, items] of Object.entries(by)) {
    qc.setQueryData<Page<DeploymentPosition>>(depKeys.positions(id), { items, next_cursor: null, has_more: false });
  }
  // A deployment missing from the snapshot may have stopped while we were disconnected: its cached positions
  // are untrustworthy, so re-read them from REST (invalidate, don't delete — REST still shows its true state).
  for (const q of qc.getQueryCache().findAll({ queryKey: ["v1", "dep"] })) {
    const [, , depId, kind] = q.queryKey as unknown as [string, string, string, string];
    if (kind === "positions" && !(depId in by)) void qc.invalidateQueries({ queryKey: q.queryKey, exact: true });
  }
}

function applySnapshot(qc: QueryClient, channel: Frame["channel"], d: Record<string, unknown>): void {
  if (channel === "deployment") applyDeploymentSnapshot(qc, d);
  else if (channel === "positions") applyPositionsSnapshot(qc, d);
  else if (channel === "pnl" || channel === "orders") void qc.invalidateQueries({ queryKey: ["v1", "dep"] });
}

const isScalar = (v: unknown): v is string | number => typeof v === "string" || typeof v === "number";

function applyPnlDelta(qc: QueryClient, id: string, d: Record<string, unknown>): void {
  if (!isScalar(d.realized) || !isScalar(d.unrealized) || !isScalar(d.equity) || !isScalar(d.ts)) {
    console.warn("Dropping malformed pnl delta", d);
    return;
  }
  qc.setQueryData<PnlResp>(depKeys.pnl(id), (old) =>
    old
      ? {
          ...old,
          realized: String(d.realized),
          unrealized: String(d.unrealized),
          today_realized: d.today_realized === undefined ? old.today_realized : String(d.today_realized),
          equity: String(d.equity),
          series: [
            ...old.series.slice(-499),
            { ts: String(d.ts), realized: String(d.realized), unrealized: String(d.unrealized), equity: String(d.equity) },
          ],
        }
      : old,
  );
}

function applyOrderDelta(qc: QueryClient, id: string, d: Record<string, unknown>): void {
  const o = d.order as Partial<DeploymentOrder> | undefined;
  if (!o?.order_id) return;
  qc.setQueryData<Page<DeploymentOrder>>(depKeys.orders(id), (old) => {
    if (!old) return old;
    const i = old.items.findIndex((x) => x.order_id === o.order_id);
    const items = i >= 0 ? old.items.map((x, j) => (j === i ? { ...x, ...o } : x)) : old.items;
    return { ...old, items };
  });
  void qc.invalidateQueries({ queryKey: depKeys.orders(id) }); // fills/costs come from REST
}

/** A coalesced data-sync progress delta (or a system snapshot, which carries `data_sync`) — not an alert. */
export function isSyncFrame(frame: Frame): boolean {
  if (frame.type === "snapshot") return frame.channel === "system";
  return (frame.data as { type?: string } | undefined)?.type === "data_sync";
}

export function applyFrame(qc: QueryClient, frame: Frame): void {
  const d = payload(frame);
  if (frame.channel === "jobs") {
    void qc.invalidateQueries({ queryKey: ["v1", "jobs"] }); // JobsPanel refetches; frames just make it prompt
    void qc.invalidateQueries({ queryKey: ["v1", "library"] }); // M30.2: gate batches move with their job
    return;
  }
  if (frame.channel === "market" || (frame.channel === "system" && isSyncFrame(frame))) {
    void qc.invalidateQueries({ queryKey: ["v1", "data-sync"], exact: true }); // M32.26: ≤ 1 frame/s per stream
    return;
  }
  if (frame.channel === "system") return; // surfaced in the System view via the store (see useDeploymentStream)
  if (frame.type === "snapshot") {
    applySnapshot(qc, frame.channel, d);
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
    applyPnlDelta(qc, id, d);
  } else if (frame.channel === "orders" && id) {
    applyOrderDelta(qc, id, d);
  }
}

/** Socket up/down. On (re)connect every per-deployment query is re-read from REST so the screen equals the server. */
export function onStreamStatus(qc: QueryClient, up: boolean): void {
  if (up) {
    void qc.invalidateQueries({ queryKey: ["v1", "dep"] });
    void qc.invalidateQueries({ queryKey: depKeys.list });
    void qc.invalidateQueries({ queryKey: depKeys.riskDaily });
  }
}
