import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";

/** Data health (DHL-01), refreshed every minute; shared by the F6 panel and the top-bar indicator. */
export function useDataHealth() {
  return useQuery({ queryKey: ["v1", "data-health"], queryFn: v1.dataHealth, refetchInterval: 60_000, staleTime: 30_000, retry: 1 });
}
