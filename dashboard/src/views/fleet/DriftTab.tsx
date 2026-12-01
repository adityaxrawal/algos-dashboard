import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1, type DeploymentV1, type DriftSide } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";

const n = (v: number | null | undefined, d = 2) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(d));
const COLOR = { info: "var(--text-muted, #888)", warn: "#f5a524", bad: "var(--neg, #e5484d)" } as const;

const ROWS: { label: string; get: (s: DriftSide) => number | null; d?: number }[] = [
  { label: "TRADES", get: (s) => s.n_trades, d: 0 },
  { label: "TRADES / DAY", get: (s) => s.trades_per_day },
  { label: "WIN RATE %", get: (s) => s.win_rate_pct, d: 1 },
  { label: "AVG NET P&L ₹", get: (s) => s.avg_net_pnl },
  { label: "AVG CHARGES ₹", get: (s) => s.avg_cost },
  { label: "AVG SLIPPAGE bps", get: (s) => s.avg_slippage_bps },
];

/** Does this deployment execute like the backtest assumed? Picks a finished run of the same strategy to compare. */
export function DriftTab({ dep }: { dep: DeploymentV1 }) {
  const runsQ = useQuery({ queryKey: ["v1", "backtests", "for", dep.strategy_id], queryFn: () => v1.backtests({ strategy: dep.strategy_id, limit: 50 }) });
  const runs = (runsQ.data?.items ?? []).filter((r) => !r.status || r.status === "completed");
  const [runId, setRunId] = useState("");
  useEffect(() => { if (!runId && runs.length) setRunId(runs[0].run_id); }, [runs, runId]);
  const q = useQuery({
    queryKey: ["v1", "drift", dep.deployment_id, runId],
    queryFn: () => v1.deploymentDrift(dep.deployment_id, runId),
    enabled: Boolean(runId),
    refetchInterval: 15_000,
  });
  const r = q.data;
  return (
    <div data-testid="drift" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <label style={{ display: "flex", flexDirection: "column", gap: 3, maxWidth: 420 }}>
        <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>COMPARE AGAINST BACKTEST</span>
        <select className="select" value={runId} onChange={(e) => setRunId(e.target.value)}>
          {runs.map((x) => <option key={x.run_id} value={x.run_id}>{x.run_id} · {x.date_from}→{x.date_to}</option>)}
        </select>
      </label>
      {runsQ.isSuccess && runs.length === 0 && <div className="mono muted">No finished backtest of {dep.strategy_id} yet — run one in F4 to compare against.</div>}
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {r && !r.comparable && <div className="mono muted" data-testid="drift-reason">{r.reason}</div>}
      {r && r.comparable && r.live && r.backtest && (
        <>
          <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>Window {r.window?.from} → {r.window?.to} (the deployment's own trading days)</div>
          {r.flags.length === 0 && <div className="mono pos">No drift detected — execution matches the backtest's assumptions.</div>}
          {r.flags.map((f) => (
            <div key={f.id} className="mono" style={{ borderLeft: `3px solid ${COLOR[f.level]}`, paddingLeft: 8 }}>
              <b style={{ color: COLOR[f.level] }}>{f.level.toUpperCase()}</b> — {f.text}
            </div>
          ))}
          <table className="term-table">
            <thead><tr><th /><th>{dep.mode.toUpperCase()}</th><th>BACKTEST</th></tr></thead>
            <tbody>
              {ROWS.map((row) => (
                <tr key={row.label}>
                  <td className="mono">{row.label}</td>
                  <td className="mono r">{n(row.get(r.live!), row.d ?? 2)}</td>
                  <td className="mono r">{n(row.get(r.backtest!), row.d ?? 2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
