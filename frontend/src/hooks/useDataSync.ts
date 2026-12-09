import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";

export const DATA_SYNC_KEY = ["v1", "data-sync"] as const;

/** SYN-01, shared by the top-bar chip and the F6 sync panel. RT-01 `data_sync` / live deltas invalidate it (≤ 1/s
 * per stream, server-side), so the slow poll is only the fallback for a dropped stream. */
export function useDataSync() {
  return useQuery({ queryKey: DATA_SYNC_KEY, queryFn: v1.dataSync, refetchInterval: 30_000, staleTime: 2_000, retry: 1 });
}
