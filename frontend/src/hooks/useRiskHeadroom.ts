import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";
import { buildGauges, type GaugeInput, worstHeadroom } from "../utils/portfolio";
import { depKeys } from "./depKeys";
import { useOrdersTodayCounts } from "./useOrdersToday";
import { usePortfolio } from "./usePortfolio";

export interface RiskHeadroom {
  gauges: (GaugeInput & { unit: "inr" | "n" })[];
  worst: ReturnType<typeof worstHeadroom>;
  killEngaged: boolean;
  killReason: string | null;
}

function buildHeadroomGauges(
  limits: NonNullable<Awaited<ReturnType<typeof v1.riskLimits>>>["limits"] | undefined,
  daily: Awaited<ReturnType<typeof v1.riskDaily>> | undefined,
  portfolioOpenPositions: number,
  acceptedOrders: number | undefined,
) {
  if (!daily) {
    return buildGauges({ limits, dailyLoss: undefined, openPositions: portfolioOpenPositions, ordersToday: acceptedOrders });
  }
  return buildGauges({
    limits,
    dailyLoss: daily.worst_loss,
    openPositions: daily.worst_positions ?? portfolioOpenPositions,
    ordersToday: daily.worst_orders_today ?? acceptedOrders,
  });
}

function killSwitchFields(limitsResp: Awaited<ReturnType<typeof v1.riskLimits>> | undefined) {
  const ks = limitsResp?.kill_switch;
  if (!ks) return { killEngaged: false, killReason: null };
  return { killEngaged: ks.engaged, killReason: ks.reason };
}

function buildRiskHeadroom(
  limitsResp: Awaited<ReturnType<typeof v1.riskLimits>> | undefined,
  daily: Awaited<ReturnType<typeof v1.riskDaily>> | undefined,
  portfolioOpenPositions: number,
  acceptedOrders: number | undefined,
): RiskHeadroom {
  const gauges = buildHeadroomGauges(limitsResp?.limits, daily, portfolioOpenPositions, acceptedOrders);
  return {
    gauges,
    worst: worstHeadroom(gauges),
    ...killSwitchFields(limitsResp),
  };
}

/** Used-vs-limit for daily loss, open positions and orders today, plus the worst of them for the top strip. */
export function useRiskHeadroom(): RiskHeadroom {
  const limitsQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  // Server-computed worst single-deployment loss today (the engine enforces the limit per deployment).
  const dailyQ = useQuery({ queryKey: depKeys.riskDaily, queryFn: v1.riskDaily, refetchInterval: 10_000 });
  const { portfolio } = usePortfolio();
  const counts = useOrdersTodayCounts();
  return buildRiskHeadroom(limitsQ.data, dailyQ.data, portfolio.openPositions, counts.accepted);
}
