import { useMemo } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { v1, type DeploymentPosition, type PnlResp } from "../api/v1";
import { aggregatePortfolio, isActiveState } from "../utils/portfolio";
import { depKeys } from "./depKeys";

function useDeploymentList() {
  return useQuery({ queryKey: depKeys.list, queryFn: () => v1.deployments({ limit: 100 }), refetchInterval: 10_000 });
}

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
