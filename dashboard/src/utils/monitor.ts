import type { DeploymentPosition, DeploymentV1, OrderRow } from "../api/v1";
import { absDec, decCmp, mulInt, sumDec } from "./decimal";
import { ACTIVE_STATES } from "./portfolio";

/** Heartbeat older than this on a running deployment is stale (same threshold as the Fleet cards). */
export const STALE_HEARTBEAT_S = 15;

type DepLite = Pick<DeploymentV1, "deployment_id" | "strategy_id" | "mode" | "state" | "capital" | "last_heartbeat_at" | "error">;

export interface DeploymentRow {
  id: string;
  strategy: string;
  mode: "paper" | "live";
  state: string;
  capital: string;
  /** realized + unrealized, or null when the P&L has not loaded (never a made-up 0). */
  pnl: string | null;
  positions: number;
  heartbeatAgeS: number | null;
  stale: boolean;
  error: string | null;
}

const isActive = (s: string) => (ACTIVE_STATES as readonly string[]).includes(s);

function rank(r: DeploymentRow): number {
  // live before paper, then running before everything else
  return (r.mode === "live" ? 0 : 10) + (r.state === "running" ? 0 : r.state === "errored" ? 1 : 2);
}

export function buildDeploymentRows(
  deps: DepLite[],
  pnlById: Record<string, { realized: string; unrealized: string } | undefined>,
  posById: Record<string, { qty: number; avg_price: string }[] | undefined>,
  nowMs: number,
): DeploymentRow[] {
  const rows = deps.map((d): DeploymentRow => {
    const p = pnlById[d.deployment_id];
    const age = d.last_heartbeat_at ? Math.max(0, (nowMs - new Date(d.last_heartbeat_at).getTime()) / 1000) : null;
    return {
      id: d.deployment_id,
      strategy: d.strategy_id,
      mode: d.mode,
      state: d.state,
      capital: d.capital,
      pnl: p ? sumDec([p.realized, p.unrealized]) : null,
      positions: posById[d.deployment_id]?.length ?? 0,
      heartbeatAgeS: age,
      stale: d.state === "running" && age !== null && age > STALE_HEARTBEAT_S,
      error: d.error,
    };
  });
  return rows.sort((a, b) => rank(a) - rank(b) || a.id.localeCompare(b.id));
}

export interface PositionRow {
  deployment_id: string;
  strategy_id: string;
  mode: "paper" | "live";
  symbol: string;
  side: "LONG" | "SHORT";
  qty: number;
  avg_price: string;
  /** |qty| × avg price (at cost). */
  exposure: string;
  product: string;
  opened_at: string | null;
}

export function flattenPositions(deps: DepLite[], posById: Record<string, DeploymentPosition[] | undefined>): PositionRow[] {
  const out: PositionRow[] = [];
  for (const d of deps) {
    if (!isActive(d.state)) continue;
    for (const p of posById[d.deployment_id] ?? []) {
      out.push({
        deployment_id: d.deployment_id,
        strategy_id: d.strategy_id,
        mode: d.mode,
        symbol: p.symbol,
        side: p.qty < 0 ? "SHORT" : "LONG",
        qty: p.qty,
        avg_price: p.avg_price,
        exposure: absDec(mulInt(p.avg_price, Math.abs(p.qty))),
        product: p.product,
        opened_at: p.opened_at,
      });
    }
  }
  return out.sort((a, b) => decCmp(b.exposure, a.exposure));
}

const TERMINAL_ORDER_STATES = ["filled", "rejected", "cancelled", "canceled", "expired"];

export function splitOrders<T extends Pick<OrderRow, "order_id" | "state" | "updated_at">>(orders: T[], fillLimit = 8) {
  const working = orders.filter((o) => !TERMINAL_ORDER_STATES.includes(o.state));
  const fills = orders
    .filter((o) => o.state === "filled")
    .sort((a, b) => (a.updated_at < b.updated_at ? 1 : a.updated_at > b.updated_at ? -1 : 0))
    .slice(0, fillLimit);
  return { working, fills };
}

export type AttentionKind = "kill" | "errored" | "stale" | "recon" | "broker";
export interface AttentionItem {
  kind: AttentionKind;
  severity: "crit" | "warn";
  text: string;
  /** Where "fix it" lives. */
  workspace: "F1_FLEET" | "F5_BLOTTER" | "F9_BROKER";
}

export function attentionItems(input: {
  rows: DeploymentRow[];
  killEngaged: boolean;
  reconciliation: { status: string; stale: boolean; diffs: number } | null;
  hasCredentials: boolean;
}): AttentionItem[] {
  const items: AttentionItem[] = [];
  if (input.killEngaged) items.push({ kind: "kill", severity: "crit", text: "Kill switch is engaged — start/resume is blocked", workspace: "F5_BLOTTER" });
  for (const r of input.rows) {
    if (r.state === "errored") {
      items.push({ kind: "errored", severity: "crit", text: `${r.strategy} (${r.id}) errored${r.error ? `: ${r.error}` : ""}`, workspace: "F1_FLEET" });
    } else if (r.stale) {
      items.push({
        kind: "stale",
        severity: r.mode === "live" ? "crit" : "warn",
        text: `${r.strategy} (${r.id}) heartbeat is ${Math.round(r.heartbeatAgeS ?? 0)}s old`,
        workspace: "F1_FLEET",
      });
    }
  }
  const rc = input.reconciliation;
  if (rc && rc.status !== "match") {
    items.push({
      kind: "recon",
      severity: rc.status === "mismatch" ? "crit" : "warn",
      text: `Broker reconciliation ${rc.status}${rc.stale ? " (stale)" : ""} — ${rc.diffs} difference(s)`,
      workspace: "F9_BROKER",
    });
  } else if (rc && rc.stale) {
    items.push({ kind: "recon", severity: "warn", text: "Broker reconciliation is stale — re-run it", workspace: "F9_BROKER" });
  }
  if (!input.hasCredentials) items.push({ kind: "broker", severity: "warn", text: "No Dhan credentials configured", workspace: "F9_BROKER" });
  return items.sort((a, b) => (a.severity === b.severity ? 0 : a.severity === "crit" ? -1 : 1));
}
