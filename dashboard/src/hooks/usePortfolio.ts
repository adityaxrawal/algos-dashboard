import { useMemo } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { v1, type DeploymentPosition, type PnlResp } from "../api/v1";
import { istDate } from "../utils/istTime";
import { aggregatePortfolio, buildGauges, isActiveState, type GaugeInput, worstHeadroom } from "../utils/portfolio";
import { depKeys } from "./useDeploymentStream";

/**
 * One shared read of "what is running and what is it making": uses the same query keys as the RT-01 stream so frames patch
 * these caches directly and every consumer (top strip, Monitor, headroom gauges) shares one fetch.
 */
export function usePortfolio() {
  const depsQ = useDeploymentList();
  const deps = useMemo(() => depsQ.data?.items ?? [], [depsQ.data?.items]);
  const active = useMemo(() => deps.filter((d) => isActiveState(d.state)), [deps]);
  const pnlQs = useQueries({
    queries: active.map((d) => ({ queryKey: depKeys.pnl(d.deployment_id), queryFn: () => v1.deploymentPnl(d.deployment_id, { series: false }), refetchInterval: 20_000 })),
  });
  const posQs = useQueries({
    queries: active.map((d) => ({ queryKey: depKeys.positions(d.deployment_id), queryFn: () => v1.deploymentPositions(d.deployment_id), refetchInterval: 20_000 })),
  });
  const pnlStamp = pnlQs.map((q) => q.dataUpdatedAt).join(",");
  const posStamp = posQs.map((q) => q.dataUpdatedAt).join(",");
  const { pnlById, posById } = useMemo(() => {
    const pnlById: Record<string, PnlResp | undefined> = {};
    const posById: Record<string, DeploymentPosition[] | undefined> = {};
    active.forEach((d, i) => {
      pnlById[d.deployment_id] = pnlQs[i]?.data;
      posById[d.deployment_id] = posQs[i]?.data?.items;
    });
    return { pnlById, posById };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, pnlStamp, posStamp]);
  const portfolio = useMemo(() => aggregatePortfolio(deps, pnlById, posById), [deps, pnlById, posById]);
  return { portfolio, deps, pnlById, posById, deployments: depsQ, ready: depsQ.isSuccess };
}

function useDeploymentList() {
  return useQuery({ queryKey: depKeys.list, queryFn: () => v1.deployments({ limit: 100 }), refetchInterval: 10_000 });
}

export interface RiskHeadroom {
  gauges: (GaugeInput & { unit: "inr" | "n" })[];
  worst: ReturnType<typeof worstHeadroom>;
  killEngaged: boolean;
  killReason: string | null;
}

/** Used-vs-limit for daily loss, open positions and orders today, plus the worst of them for the top strip. */
export function useRiskHeadroom(): RiskHeadroom {
  const limitsQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  // Server-computed worst single-deployment loss today (the engine enforces the limit per deployment).
  const dailyQ = useQuery({ queryKey: depKeys.riskDaily, queryFn: v1.riskDaily, refetchInterval: 10_000 });
  const { portfolio } = usePortfolio();
  const counts = useOrdersTodayCounts();
  const gauges = buildGauges({
    limits: limitsQ.data?.limits,
    dailyLoss: dailyQ.data?.worst_loss,
    openPositions: dailyQ.data?.worst_positions ?? portfolio.openPositions,
    ordersToday: dailyQ.data?.worst_orders_today ?? counts.accepted, // rejected orders never count toward the per-day cap
  });
  return {
    gauges,
    worst: worstHeadroom(gauges),
    killEngaged: limitsQ.data?.kill_switch.engaged ?? false,
    killReason: limitsQ.data?.kill_switch.reason ?? null,
  };
}

/** Today's orders (the IST trading day). Shared by the headroom gauge and the Monitor. */
export function useOrdersToday() {
  const today = istDate();
  const q = useQuery({
    queryKey: ["v1", "orders", "today", today],
    queryFn: () => v1.orders({ from: today, to: today, limit: 200 }),
    refetchInterval: 20_000,
  });
  return { ...q, rows: q.data?.items ?? [] };
}

/** Exact counts of today's (IST) orders in one request: all, and how many were rejected (the list below is capped at 200). */
export function useOrdersTodayCounts(): { total: number | undefined; rejected: number | undefined; accepted: number | undefined } {
  const today = istDate();
  const q = useQuery({
    queryKey: ["v1", "orders", "count", today],
    queryFn: () => v1.ordersCount({ from: today, to: today }),
    refetchInterval: 20_000,
  });
  const d = q.data;
  return { total: d?.count, rejected: d?.rejected, accepted: d ? d.count - d.rejected : undefined };
}
