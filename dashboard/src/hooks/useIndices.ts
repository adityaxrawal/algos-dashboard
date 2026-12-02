import { useQuery } from "@tanstack/react-query";
import { ApiClientError } from "../api/client";
import { v1 } from "../api/v1";

/** NIFTY / BANKNIFTY / INDIA VIX (MKT-01). `unavailable` = no broker credentials → the strip hides instead of erroring. */
export function useIndices() {
  const q = useQuery({
    queryKey: ["v1", "market", "indices"],
    queryFn: v1.marketIndices,
    refetchInterval: 10_000, // server caches 5 s; Dhan allows 1 req/s account-wide
    retry: false,
    refetchIntervalInBackground: false,
    // A failed poll keeps the last good prices on screen (flagged STALE) rather than replacing them.
  });
  const unavailable = q.error instanceof ApiClientError && q.error.status === 412;
  return { ...q, unavailable };
}
