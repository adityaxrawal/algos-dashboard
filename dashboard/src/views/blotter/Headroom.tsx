import { useQueries, useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { depKeys } from "../../hooks/useDeploymentStream";

function Gauge({ label, used, limit, unit = "" }: { label: string; used: number; limit: number | null; unit?: string }) {
  const pct = limit && limit > 0 ? Math.min(100, (used / limit) * 100) : 0;
  const hot = pct > 80;
  return (
    <div className="kpi-box">
      <div className="kpi-label">{label}</div>
      <div className={`kpi-val ${hot ? "amber" : ""}`}>{unit}{used.toLocaleString("en-IN")}{limit ? ` / ${unit}${limit.toLocaleString("en-IN")}` : " / no limit"}</div>
      <div style={{ height: 4, background: "var(--border)", marginTop: 4 }}>
        <div style={{ height: 4, width: `${pct}%`, background: hot ? "var(--amber)" : "var(--pos, #3fb950)" }} />
      </div>
    </div>
  );
}

/** Used-vs-limit gauges (daily loss, open positions, orders today); amber above 80 %. */
export function Headroom() {
  const limitsQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  const depsQ = useQuery({ queryKey: depKeys.list, queryFn: () => v1.deployments({ limit: 100 }), refetchInterval: 10_000 });
  const active = (depsQ.data?.items ?? []).filter((d) => ["running", "paused", "pausing"].includes(d.state));
  const pnl = useQueries({ queries: active.map((d) => ({ queryKey: depKeys.pnl(d.deployment_id), queryFn: () => v1.deploymentPnl(d.deployment_id), refetchInterval: 20_000 })) });
  const pos = useQueries({ queries: active.map((d) => ({ queryKey: depKeys.positions(d.deployment_id), queryFn: () => v1.deploymentPositions(d.deployment_id), refetchInterval: 20_000 })) });
  const today = new Date().toISOString().slice(0, 10);
  const ordersQ = useQuery({ queryKey: ["v1", "orders", "today", today], queryFn: () => v1.orders({ from: today, to: today, limit: 200 }), refetchInterval: 20_000 });

  const loss = pnl.reduce((a, q) => a + Math.min(0, Number(q.data?.realized ?? 0) + Number(q.data?.unrealized ?? 0)), 0) * -1;
  const open = pos.reduce((a, q) => a + (q.data?.items.length ?? 0), 0);
  const lim = limitsQ.data?.limits;
  const num = (v: string | null | undefined) => (v === null || v === undefined ? null : Number(v));
  return (
    <div className="kpi-strip">
      <Gauge label="DAILY LOSS (realised + open)" used={Math.round(loss)} limit={num(lim?.max_daily_loss)} unit="₹" />
      <Gauge label="OPEN POSITIONS" used={open} limit={num(lim?.max_open_positions)} />
      <Gauge label="ORDERS TODAY" used={(ordersQ.data?.items ?? []).filter((o) => o.state !== "rejected").length} limit={num(lim?.max_orders_per_day)} />
    </div>
  );
}
