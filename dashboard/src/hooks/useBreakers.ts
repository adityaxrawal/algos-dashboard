import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";

export const BREAKERS_KEY = ["v1", "risk", "breakers"] as const;

/** M21 drawdown breakers (account / equity sleeve / F&O sleeve), shared by the top bar, Fleet, Monitor and F5 RISK. */
export function useBreakers() {
  return useQuery({ queryKey: BREAKERS_KEY, queryFn: v1.riskBreakers, refetchInterval: 15_000, staleTime: 10_000 });
}

/** Tripped breakers only. */
export function useTrippedBreakers() {
  const q = useBreakers();
  return (q.data?.items ?? []).filter((b) => b.tripped);
}
