import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** What the server will do with this request (hold-out lock, trials it adds) — asked while the form is valid. */
export function useTrialPreview(kind: "backtest" | "research", request: object | null) {
  const key = useDebounced(request === null ? "" : JSON.stringify(request), 400);
  return useQuery({
    queryKey: ["v1", "research", "preview", kind, key],
    queryFn: () => v1.trialPreview(kind, JSON.parse(key)),
    enabled: key !== "",
    retry: false,
  });
}

/** The strategy's prereg binding (hold-out start, gate status, recorded trials); nulls when unregistered. */
export function usePreregBinding(strategyId: string) {
  return useQuery({
    queryKey: ["v1", "research", "binding", strategyId],
    queryFn: () => v1.researchBinding(strategyId),
    enabled: Boolean(strategyId),
    staleTime: 15_000,
  });
}
