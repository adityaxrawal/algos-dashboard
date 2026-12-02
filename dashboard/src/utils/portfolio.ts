import type { DeploymentPosition, DeploymentV1, PnlResp } from "../api/v1";
import { headroom, type HeadroomLevel } from "./headroom";
import { absDec, decSign, mulInt, sumDec } from "./decimal";

/** States in which a deployment can still hold positions or P&L that matters right now. */
export const ACTIVE_STATES = ["running", "paused", "pausing", "stopping", "errored"] as const;
export const isActiveState = (s: string): boolean => (ACTIVE_STATES as readonly string[]).includes(s);

export interface ModeTotals {
  realized: string;
  unrealized: string;
  total: string;
  /** Σ |qty| × avg price — exposure at cost (the positions payload carries no live price). */
  exposure: string;
  openPositions: number;
  deployments: number;
  /** False while any active deployment is still missing its pnl or positions (show "—", not a wrong 0). */
  loaded: boolean;
}

export interface Portfolio {
  paper: ModeTotals;
  live: ModeTotals;
  /** Sum of the losing deployments' totals, as a positive number (the daily-loss gauge's "used"). Both modes. */
  dailyLoss: string;
  openPositions: number;
}

type DepLite = Pick<DeploymentV1, "deployment_id" | "mode" | "state">;
type PnlLite = Pick<PnlResp, "realized" | "unrealized">;
type PosLite = Pick<DeploymentPosition, "qty" | "avg_price">;

function emptyTotals(): ModeTotals {
  return { realized: "0", unrealized: "0", total: "0", exposure: "0", openPositions: 0, deployments: 0, loaded: true };
}

export function aggregatePortfolio(
  deps: DepLite[],
  pnlById: Record<string, PnlLite | undefined>,
  posById: Record<string, PosLite[] | undefined>,
): Portfolio {
  const out: Portfolio = { paper: emptyTotals(), live: emptyTotals(), dailyLoss: "0", openPositions: 0 };
  const losses: string[] = [];
  const acc = { paper: { r: [] as string[], u: [] as string[], e: [] as string[] }, live: { r: [] as string[], u: [] as string[], e: [] as string[] } };
  for (const d of deps) {
    if (!isActiveState(d.state)) continue;
    const m = d.mode === "live" ? "live" : "paper";
    const t = out[m];
    t.deployments += 1;
    const p = pnlById[d.deployment_id];
    const ps = posById[d.deployment_id];
    if (!p || !ps) t.loaded = false;
    if (p) {
      acc[m].r.push(p.realized);
      acc[m].u.push(p.unrealized);
      const total = sumDec([p.realized, p.unrealized]);
      if (decSign(total) === -1) losses.push(absDec(total));
    }
    if (ps) {
      t.openPositions += ps.length;
      out.openPositions += ps.length;
      for (const x of ps) acc[m].e.push(absDec(mulInt(x.avg_price, Math.abs(x.qty))));
    }
  }
  for (const m of ["paper", "live"] as const) {
    out[m].realized = sumDec(acc[m].r);
    out[m].unrealized = sumDec(acc[m].u);
    out[m].total = sumDec([out[m].realized, out[m].unrealized]);
    out[m].exposure = sumDec(acc[m].e);
  }
  out.dailyLoss = sumDec(losses);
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
