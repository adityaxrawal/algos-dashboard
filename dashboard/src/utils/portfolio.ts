import type { DeploymentPosition, DeploymentV1, PnlResp, RiskLimitsResp } from "../api/v1";
import { headroom, type HeadroomLevel } from "./headroom";
import { absDec, mulInt, sumDec } from "./decimal";

/**
 * States in which a deployment can still hold positions or P&L that matters right now (an `errored` one can hold an
 * orphaned position). Must equal the backend's STREAM_STATES (services/deployments.py, also served in
 * GET /system/status → deployments.stream_states); tests/test_frontend_f0.py fails if the two lists diverge.
 */
export const ACTIVE_STATES = ["preflight", "running", "paused", "pausing", "stopping", "errored"] as const;
export const isActiveState = (s: string): boolean => (ACTIVE_STATES as readonly string[]).includes(s);

export interface ModeTotals {
  /** Lifetime (since each deployment started). */
  realized: string;
  unrealized: string;
  total: string;
  /** Today's (IST) realized + the current unrealized — what a daily-loss limit is about. */
  todayRealized: string;
  todayTotal: string;
  /** Live exposure (notional for options when spot is known, else |qty| × LTP or avg price). */
  exposure: string;
  openPositions: number;
  deployments: number;
  /** False while any active deployment is still missing its pnl or positions (show "—", not a wrong 0). */
  loaded: boolean;
}

export interface Portfolio {
  paper: ModeTotals;
  live: ModeTotals;
  openPositions: number;
}

type DepLite = Pick<DeploymentV1, "deployment_id" | "mode" | "state">;
type PnlLite = Pick<PnlResp, "realized" | "unrealized" | "today_realized">;
type PosLite = Pick<DeploymentPosition, "qty" | "avg_price" | "ltp" | "notional">;

function emptyTotals(): ModeTotals {
  return { realized: "0", unrealized: "0", total: "0", todayRealized: "0", todayTotal: "0", exposure: "0", openPositions: 0, deployments: 0, loaded: true };
}

interface ModeAcc {
  r: string[];
  u: string[];
  t: string[];
  e: string[];
}

function pushPositions(acc: ModeAcc, ps: PosLite[]): void {
  for (const x of ps) {
    acc.e.push(absDec(x.notional ?? mulInt(x.ltp ?? x.avg_price, Math.abs(x.qty))));
  }
}

function accumulateDeployment(
  d: DepLite,
  out: Portfolio,
  acc: { paper: ModeAcc; live: ModeAcc },
  pnlById: Record<string, PnlLite | undefined>,
  posById: Record<string, PosLite[] | undefined>,
): void {
  if (!isActiveState(d.state)) return;
  const m = d.mode === "live" ? "live" : "paper";
  const t = out[m];
  t.deployments += 1;
  const p = pnlById[d.deployment_id];
  const ps = posById[d.deployment_id];
  if (!p || !ps) t.loaded = false;
  if (p) {
    acc[m].r.push(p.realized);
    acc[m].u.push(p.unrealized);
    acc[m].t.push(p.today_realized);
  }
  if (ps) {
    t.openPositions += ps.length;
    out.openPositions += ps.length;
    pushPositions(acc[m], ps);
  }
}

function finalizeModeTotals(totals: ModeTotals, acc: ModeAcc): void {
  totals.realized = sumDec(acc.r);
  totals.unrealized = sumDec(acc.u);
  totals.total = sumDec([totals.realized, totals.unrealized]);
  totals.todayRealized = sumDec(acc.t);
  totals.todayTotal = sumDec([totals.todayRealized, totals.unrealized]);
  totals.exposure = sumDec(acc.e);
}

export function aggregatePortfolio(
  deps: DepLite[],
  pnlById: Record<string, PnlLite | undefined>,
  posById: Record<string, PosLite[] | undefined>,
): Portfolio {
  const out: Portfolio = { paper: emptyTotals(), live: emptyTotals(), openPositions: 0 };
  const mk = (): ModeAcc => ({ r: [], u: [], t: [], e: [] });
  const acc = { paper: mk(), live: mk() };
  for (const d of deps) {
    accumulateDeployment(d, out, acc, pnlById, posById);
  }
  finalizeModeTotals(out.paper, acc.paper);
  finalizeModeTotals(out.live, acc.live);
  return out;
}

export interface GaugeInput {
  label: string;
  used: string | null | undefined;
  limit: string | null | undefined;
}

const RANK: Record<HeadroomLevel, number> = { none: 0, ok: 1, warn: 2, crit: 3 };

/** The gauge closest to (or over) its limit — what the top strip shows as "risk headroom". */
export function worstHeadroom(gauges: GaugeInput[]): { label: string; level: HeadroomLevel; pct: number } {
  let best = { label: "", level: "none" as HeadroomLevel, pct: 0 };
  for (const g of gauges) {
    const h = headroom(g.used, g.limit);
    if (RANK[h.level] > RANK[best.level] || (h.level === best.level && h.pct > best.pct)) {
      best = { label: g.label, level: h.level, pct: h.pct };
    }
  }
  return best;
}

/**
 * The three headroom gauges. DAILY LOSS and ORDERS TODAY use the server's figures (`/risk/daily`, `/orders/count`):
 * the browser no longer sums deployments or counts a capped page. `undefined` = not loaded yet (shown as "—", not 0).
 */
export function buildGauges(input: {
  limits: RiskLimitsResp["limits"] | undefined;
  dailyLoss: string | undefined;
  openPositions: number;
  ordersToday: number | undefined;
}): (GaugeInput & { unit: "inr" | "n" })[] {
  const lim = input.limits;
  return [
    { label: "DAILY LOSS", used: input.dailyLoss, limit: lim?.max_daily_loss, unit: "inr" },
    { label: "OPEN POSITIONS", used: String(input.openPositions), limit: lim?.max_open_positions, unit: "n" },
    { label: "ORDERS TODAY", used: input.ordersToday === undefined ? undefined : String(input.ordersToday), limit: lim?.max_orders_per_day, unit: "n" },
  ];
}
