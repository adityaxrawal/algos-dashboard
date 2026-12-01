import { useMemo } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";
import { ACTIVE_STATES, aggregatePortfolio, type GaugeInput, type Portfolio, worstHeadroom } from "../utils/portfolio";
import { depKeys } from "./useDeploymentStream";

/**
 * One shared read of "what is running and what is it making": uses the same query keys as the RT-01 stream so frames patch
 * these caches directly and every consumer (top strip, Monitor, headroom gauges) shares one fetch.
 */
export function usePortfolio(): { portfolio: Portfolio; deployments: ReturnType<typeof useDeploymentList>; ready: boolean } {
  const depsQ = useDeploymentList();
  const deps = depsQ.data?.items ?? [];
  const active = useMemo(() => deps.filter((d) => (ACTIVE_STATES as readonly string[]).includes(d.state)), [deps]);
  const pnlQs = useQueries({
    queries: active.map((d) => ({ queryKey: depKeys.pnl(d.deployment_id), queryFn: () => v1.deploymentPnl(d.deployment_id), refetchInterval: 20_000 })),
  });
  const posQs = useQueries({
    queries: active.map((d) => ({ queryKey: depKeys.positions(d.deployment_id), queryFn: () => v1.deploymentPositions(d.deployment_id), refetchInterval: 20_000 })),
  });
  const portfolio = useMemo(() => {
    const pnlById: Record<string, { realized: string; unrealized: string } | undefined> = {};
    const posById: Record<string, { qty: number; avg_price: string }[] | undefined> = {};
    active.forEach((d, i) => {
      pnlById[d.deployment_id] = pnlQs[i]?.data;
      posById[d.deployment_id] = posQs[i]?.data?.items;
    });
    return aggregatePortfolio(deps, pnlById, posById);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deps, active, ...pnlQs.map((q) => q.dataUpdatedAt), ...posQs.map((q) => q.dataUpdatedAt)]);
  return { portfolio, deployments: depsQ, ready: depsQ.isSuccess };
}

function useDeploymentList() {
  return useQuery({ queryKey: depKeys.list, queryFn: () => v1.deployments({ limit: 100 }), refetchInterval: 10_000 });
}

export interface RiskHeadroom {
  gauges: (GaugeInput & { readout: string; unit: "inr" | "n" })[];
  worst: ReturnType<typeof worstHeadroom>;
  killEngaged: boolean;
  killReason: string | null;
}

/** Used-vs-limit for daily loss, open positions and orders today, plus the worst of them for the top strip. */
export function useRiskHeadroom(): RiskHeadroom {
  const limitsQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  const { portfolio } = usePortfolio();
  const today = new Date().toISOString().slice(0, 10);
  const ordersQ = useQuery({
    queryKey: ["v1", "orders", "today", today],
    queryFn: () => v1.orders({ from: today, to: today, limit: 200 }),
    refetchInterval: 20_000,
  });
  const lim = limitsQ.data?.limits;
  const ordersToday = String((ordersQ.data?.items ?? []).filter((o) => o.state !== "rejected").length);
  const gauges: RiskHeadroom["gauges"] = [
    { label: "DAILY LOSS", used: portfolio.dailyLoss, limit: lim?.max_daily_loss, readout: "", unit: "inr" },
    { label: "OPEN POSITIONS", used: String(portfolio.openPositions), limit: lim?.max_open_positions, readout: "", unit: "n" },
    { label: "ORDERS TODAY", used: ordersToday, limit: lim?.max_orders_per_day, readout: "", unit: "n" },
  ];
  return {
    gauges,
    worst: worstHeadroom(gauges),
    killEngaged: limitsQ.data?.kill_switch.engaged ?? false,
    killReason: limitsQ.data?.kill_switch.reason ?? null,
  };
}
