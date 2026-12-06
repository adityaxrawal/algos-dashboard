import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1, type DeploymentV1, type DriftSide } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { fmtDec } from "../../utils/decimalFormat";

const n = (v: number | null | undefined, d = 2) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(d));
const COLOR = { info: "var(--text-muted, #888)", warn: "#f5a524", bad: "var(--neg, #e5484d)" } as const;

const ROWS: { label: string; fmt: (s: DriftSide) => string }[] = [
  { label: "TRADES", fmt: (s) => n(s.n_trades, 0) },
  { label: "TRADES / DAY", fmt: (s) => n(s.trades_per_day) },
  { label: "WIN RATE %", fmt: (s) => n(s.win_rate_pct, 1) },
  { label: "AVG NET P&L ₹", fmt: (s) => fmtDec(s.avg_net_pnl, { dp: 2 }) },
  { label: "AVG CHARGES ₹", fmt: (s) => fmtDec(s.avg_cost, { dp: 2 }) },
  { label: "AVG SLIPPAGE bps", fmt: (s) => n(s.avg_slippage_bps) },
  { label: "ES 95% %", fmt: (s) => n(s.es_95_pct) },
];

type DriftData = NonNullable<Awaited<ReturnType<typeof v1.deploymentDrift>>>;

function DriftFlags({ flags }: { flags: DriftData["flags"] }) {
  if (flags.length === 0) {
    return <div className="mono pos">No drift detected — execution matches the backtest&apos;s assumptions.</div>;
  }
  return (
    <>
      {flags.map((f) => (
        <div key={f.id} className="mono" style={{ borderLeft: `3px solid ${COLOR[f.level]}`, paddingLeft: 8 }}>
          <b style={{ color: COLOR[f.level] }}>{f.level.toUpperCase()}</b> — {f.text}
        </div>
      ))}
    </>
  );
}

function DriftWindowLine({ window }: { window: DriftData["window"] }) {
  if (!window) return null;
  return <div className="mono muted fs-micro">Window {window.from} → {window.to} (the deployment&apos;s own trading days)</div>;
}

function DriftComparison({ dep, r }: { dep: DeploymentV1; r: DriftData }) {
  if (!r.comparable) return null;
  const { live, backtest } = r;
  if (!live || !backtest) return null;
  return (
    <>
      <DriftWindowLine window={r.window} />
      <DriftFlags flags={r.flags} />
      <table className="term-table">
        <thead><tr><th /><th>{dep.mode.toUpperCase()}</th><th>BACKTEST</th></tr></thead>
        <tbody>
          {ROWS.map((row) => (
            <tr key={row.label}>
              <td className="mono">{row.label}</td>
              <td className="mono r">{row.fmt(live)}</td>
              <td className="mono r">{row.fmt(backtest)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function NoBacktestRunsNote({ runsSuccess, runsCount, strategyId }: { runsSuccess: boolean; runsCount: number; strategyId: string }) {
  if (!runsSuccess || runsCount > 0) return null;
  return <div className="mono muted">No finished backtest of {strategyId} yet — run one in F4 to compare against.</div>;
}

function DriftResultBody({
  dep,
  runsSuccess,
  runsCount,
  q,
}: {
  dep: DeploymentV1;
  runsSuccess: boolean;
  runsCount: number;
  q: { isError: boolean; error: unknown; data?: DriftData; refetch: () => Promise<unknown> };
}) {
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const r = q.data;
  if (!r) return <NoBacktestRunsNote runsSuccess={runsSuccess} runsCount={runsCount} strategyId={dep.strategy_id} />;
  if (!r.comparable) return <div className="mono muted" data-testid="drift-reason">{r.reason}</div>;
  return <DriftComparison dep={dep} r={r} />;
}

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
  return (
    <div data-testid="drift" className="stack">
      <label className="u-d-flex u-fd-column u-gap-3px u-mw-420px">
        <span className="muted mono fs-micro">COMPARE AGAINST BACKTEST</span>
        <select className="select" value={runId} onChange={(e) => setRunId(e.target.value)}>
          {runs.map((x) => <option key={x.run_id} value={x.run_id}>{x.run_id} · {x.date_from}→{x.date_to}</option>)}
        </select>
      </label>
      <DriftResultBody dep={dep} runsSuccess={runsQ.isSuccess} runsCount={runs.length} q={q} />
    </div>
  );
}
