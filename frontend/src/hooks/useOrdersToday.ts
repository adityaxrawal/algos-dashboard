import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";
import { istDate } from "../utils/istTime";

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
