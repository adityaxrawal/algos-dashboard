import type { DeploymentPosition, DeploymentV1, EdgeState, OrderRow } from "../api/v1";
import { absDec, decCmp, mulInt, sumDec } from "./decimal";
import { isActiveState } from "./portfolio";

/** Heartbeat older than this on a running deployment is stale (same threshold as the Fleet cards). */
const STALE_HEARTBEAT_S = 15;
/** A `failed` deployment younger than this is shown in NEEDS ATTENTION. */
const FAILED_RECENT_MS = 24 * 3600 * 1000;

type DepLite = Pick<DeploymentV1, "deployment_id" | "strategy_id" | "mode" | "state" | "capital" | "last_heartbeat_at" | "error"> &
  Partial<Pick<DeploymentV1, "created_at" | "started_at" | "stopped_at" | "edge">>;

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
  /** Last lifecycle timestamp we know (stopped, else started, else created) — ages out old failures. */
  lastChangeAt: string | null;
  /** M23.1 edge-decay judgement, when the deployment has one. */
  edge: EdgeState | null;
}

function rank(r: DeploymentRow): number {
  // live before paper, then running before everything else
  return (r.mode === "live" ? 0 : 10) + (r.state === "running" ? 0 : r.state === "errored" ? 1 : 2);
}

function heartbeatAgeS(ts: string | null | undefined, nowMs: number): number | null {
  return ts ? Math.max(0, (nowMs - new Date(ts).getTime()) / 1000) : null;
}

function lastDeploymentChange(d: DepLite): string | null {
  return d.stopped_at ?? d.started_at ?? d.created_at ?? null;
}

function toDeploymentRow(
  d: DepLite,
  pnlById: Record<string, { realized: string; unrealized: string } | undefined>,
  posById: Record<string, { qty: number; avg_price: string }[] | undefined>,
  nowMs: number,
): DeploymentRow {
  const p = pnlById[d.deployment_id];
  const age = heartbeatAgeS(d.last_heartbeat_at, nowMs);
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
    lastChangeAt: lastDeploymentChange(d),
    edge: d.edge ?? null,
  };
}

export function buildDeploymentRows(
  deps: DepLite[],
  pnlById: Record<string, { realized: string; unrealized: string } | undefined>,
  posById: Record<string, { qty: number; avg_price: string }[] | undefined>,
  nowMs: number,
): DeploymentRow[] {
  return deps
    .map((d) => toDeploymentRow(d, pnlById, posById, nowMs))
    .sort((a, b) => rank(a) - rank(b) || a.id.localeCompare(b.id));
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
    if (!isActiveState(d.state)) continue;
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

export type AttentionKind = "kill" | "breaker" | "errored" | "failed" | "paused" | "stale" | "edge" | "recon" | "broker";
export interface AttentionItem {
  kind: AttentionKind;
  severity: "crit" | "warn";
  text: string;
  /** Where "fix it" lives. */
  workspace: "F1_FLEET" | "F5_BLOTTER" | "F9_BROKER";
}

function errorSuffix(err: string | null): string {
  return err ? `: ${err}` : "";
}

function modeSeverity(mode: DeploymentRow["mode"]): "crit" | "warn" {
  return mode === "live" ? "crit" : "warn";
}

function erroredAttention(r: DeploymentRow): AttentionItem | null {
  if (r.state !== "errored") return null;
  return { kind: "errored", severity: "crit", text: `${r.strategy} (${r.id}) errored${errorSuffix(r.error)}`, workspace: "F1_FLEET" };
}

function failedAttention(r: DeploymentRow, nowMs: number): AttentionItem | null {
  if (r.state !== "failed" || !r.lastChangeAt) return null;
  // Only a recent failure is an alert; a failure from last week is history (it stays in the Fleet list).
  const at = new Date(r.lastChangeAt).getTime();
  if (!Number.isFinite(at) || nowMs - at > FAILED_RECENT_MS) return null;
  return { kind: "failed", severity: modeSeverity(r.mode), text: `${r.strategy} (${r.id}) failed to start${errorSuffix(r.error)}`, workspace: "F1_FLEET" };
}

function pausedAttention(r: DeploymentRow): AttentionItem | null {
  if ((r.state !== "paused" && r.state !== "pausing") || !r.error) return null;
  // The platform pauses a deployment when the broker rejects the token; a manual pause carries no error.
  const workspace = /auth|token/i.test(r.error) ? "F9_BROKER" : "F1_FLEET";
  return { kind: "paused", severity: modeSeverity(r.mode), text: `${r.strategy} (${r.id}) paused: ${r.error}`, workspace };
}

function staleAttention(r: DeploymentRow): AttentionItem | null {
  if (!r.stale) return null;
  return { kind: "stale", severity: modeSeverity(r.mode), text: `${r.strategy} (${r.id}) heartbeat is ${Math.round(r.heartbeatAgeS ?? 0)}s old`, workspace: "F1_FLEET" };
}

function pctText(x: number | undefined): string {
  return x === undefined ? "?" : `${(x * 100).toFixed(2)}%`;
}

/** M23.1: below the gate OOS band → halved (still trading), or stopped by the monitor (recent only, like a failure). */
function edgeAttention(r: DeploymentRow, nowMs: number): AttentionItem | null {
  const e = r.edge;
  if (!e) return null;
  const where = `return ${pctText(e.cum_return)} after ${e.sessions} sessions < band p5 ${pctText(e.p5)}`;
  if (e.stopped_on && r.state === "stopped") {
    const at = r.lastChangeAt ? new Date(r.lastChangeAt).getTime() : NaN;
    if (!Number.isFinite(at) || nowMs - at > FAILED_RECENT_MS) return null;
    return { kind: "edge", severity: "crit", text: `${r.strategy} (${r.id}) stopped by edge decay: ${where}`, workspace: "F1_FLEET" };
  }
  if (e.halved_on && ["running", "paused", "pausing"].includes(r.state)) {
    const text = e.status === "below" ? `${r.strategy} (${r.id}) below its edge band — size halved: ${where}`
      : `${r.strategy} (${r.id}) halved by edge decay on ${e.halved_on}; a later session below the band stops it`;
    return { kind: "edge", severity: modeSeverity(r.mode), text, workspace: "F1_FLEET" };
  }
  return null;
}

function rowAttention(r: DeploymentRow, nowMs: number): AttentionItem | null {
  return erroredAttention(r) ?? failedAttention(r, nowMs) ?? pausedAttention(r) ?? staleAttention(r) ?? edgeAttention(r, nowMs);
}

function reconAttention(rc: { status: string; stale: boolean; diffs: number } | null): AttentionItem | null {
  if (!rc) return null;
  if (rc.status !== "match") {
    return {
      kind: "recon",
      severity: rc.status === "mismatch" ? "crit" : "warn",
      text: `Broker reconciliation ${rc.status}${rc.stale ? " (stale)" : ""} — ${rc.diffs} difference(s)`,
      workspace: "F9_BROKER",
    };
  }
  return rc.stale ? { kind: "recon", severity: "warn", text: "Broker reconciliation is stale — re-run it", workspace: "F9_BROKER" } : null;
}

export function attentionItems(input: {
  rows: DeploymentRow[];
  killEngaged: boolean;
  /** M21 drawdown breakers that are tripped (new entries in their scope are paused until a typed release). */
  trippedBreakers?: { label: string; drawdown_pct: number; limit_pct: number }[];
  reconciliation: { status: string; stale: boolean; diffs: number } | null;
  hasCredentials: boolean;
  nowMs?: number;
}): AttentionItem[] {
  const items: AttentionItem[] = [];
  const nowMs = input.nowMs ?? Date.now();
  if (input.killEngaged) items.push({ kind: "kill", severity: "crit", text: "Kill switch is engaged — start/resume is blocked", workspace: "F5_BLOTTER" });
  for (const b of input.trippedBreakers ?? []) {
    items.push({
      kind: "breaker",
      severity: "crit",
      text: `${b.label} drawdown breaker tripped (${b.drawdown_pct.toFixed(2)}% ≥ ${b.limit_pct.toFixed(0)}%) — entries paused; release on F5`,
      workspace: "F5_BLOTTER",
    });
  }
  for (const r of input.rows) {
    const item = rowAttention(r, nowMs);
    if (item) items.push(item);
  }
  const recon = reconAttention(input.reconciliation);
  if (recon) items.push(recon);
  if (!input.hasCredentials) items.push({ kind: "broker", severity: "warn", text: "No Dhan credentials configured", workspace: "F9_BROKER" });
  return items.sort((a, b) => (a.severity === b.severity ? 0 : a.severity === "crit" ? -1 : 1));
}
