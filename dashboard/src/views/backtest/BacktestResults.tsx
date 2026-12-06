import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { v1, type SegmentStats } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Loading } from "../../components/ui/States";
import { useTerminalStore } from "../../store/terminalStore";
import { decSign } from "../../utils/decimal";
import { fmtDec } from "../../utils/decimalFormat";
import { AnalyticsPanel } from "./AnalyticsPanel";
import { EquityChart } from "./EquityChart";
import { MonteCarloPanel } from "./MonteCarloPanel";

function fmtDefinedVal(v: unknown): string {
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(4);
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}

export const fmtBacktestVal = (v: unknown): string =>
  v === null || v === undefined ? "—" : fmtDefinedVal(v);

const pnlClass = (n: number) => (n > 0 ? "pos" : n < 0 ? "neg" : "");
const ACTIVE = new Set(["queued", "running"]);
const DEFAULT_TRADE_COLS = [
  "entry_ts", "exit_ts", "symbol", "side", "qty",
  "entry_price", "exit_price", "gross_pnl", "costs", "net_pnl", "exit_reason",
];
const SIGN_CLS: Record<number, string> = { 1: "pos", [-1]: "neg" };

function Segment({ title, s }: { title: string; s: SegmentStats }) {
  const sg = decSign(s.net_pnl) ?? 0;
  const winStr = s.win_rate === null ? "—" : `${(s.win_rate * 100).toFixed(1)}%`;
  return (
    <div className="kpi-box">
      <div className="kpi-label">{title}</div>
      <div className={`kpi-val ${SIGN_CLS[sg] ?? ""}`}>{fmtDec(s.net_pnl, { dp: 2 })}</div>
      <div className="kpi-sub">
        {s.trades} trades · win {winStr} · PF {fmtBacktestVal(s.profit_factor)}
      </div>
    </div>
  );
}

function Bars({ title, data }: { title: string; data: Record<string, number> }) {
  const entries = Object.entries(data);
  if (entries.length === 0) return null;
  const max = Math.max(...entries.map(([, v]) => Math.abs(v))) || 1;
  return (
    <div>
      <div className="muted mono fs-micro">{title}</div>
      {entries.map(([k, v]) => (
        <div key={k} className="mono row">
          <span className="u-w-70px">{k}</span>
          <span
            style={{
              display: "inline-block",
              height: 8,
              width: `${(Math.abs(v) / max) * 160}px`,
              background: v >= 0 ? "var(--pos, #3fb950)" : "var(--neg, #e5484d)",
            }}
          />
          <span className={pnlClass(v)}>{v.toFixed(2)}</span>
        </div>
      ))}
    </div>
  );
}

function pickTradeCols(sample: Record<string, unknown>, showAll: boolean): string[] {
  const allKeys = Object.keys(sample);
  if (showAll) return allKeys;
  const defaults = DEFAULT_TRADE_COLS.filter((c) => allKeys.includes(c));
  return defaults.length ? defaults : allKeys.slice(0, 9);
}

function TradesToolbar({
  showAllCols,
  allCount,
  onToggleCols,
  canPrev,
  canNext,
  onPrev,
  onNext,
}: {
  showAllCols: boolean;
  allCount: number;
  onToggleCols: () => void;
  canPrev: boolean;
  canNext: boolean;
  onPrev: () => void;
  onNext: () => void;
}) {
  const toggleLabel = showAllCols ? "DEFAULT COLUMNS" : `ALL COLUMNS (${allCount})`;
  return (
    <div className="u-d-flex u-ai-center u-jc-space-between u-gap-8px">
      <button type="button" className="btn btn-xs" onClick={onToggleCols}>{toggleLabel}</button>
      <div className="u-d-flex u-gap-6px">
        <button type="button" className="btn btn-xs" disabled={!canPrev} onClick={onPrev}>PREV</button>
        <button type="button" className="btn btn-xs" disabled={!canNext} onClick={onNext}>NEXT</button>
      </div>
    </div>
  );
}

type TradesResp = Awaited<ReturnType<typeof v1.backtestTrades>>;

function TradesSection({
  tradesData,
  canPrev,
  onPrev,
  onNext,
}: {
  tradesData: TradesResp | undefined;
  canPrev: boolean;
  onPrev: () => void;
  onNext: (cursor: string) => void;
}) {
  const [showAllCols, setShowAllCols] = useState(false);
  if (!tradesData) return null;
  const trades = tradesData.items;
  if (trades.length === 0) return <div className="mono muted">NO TRADES.</div>;

  const allCount = Object.keys(trades[0]).length;
  const tradeCols = pickTradeCols(trades[0], showAllCols);
  const nextCursor = tradesData.next_cursor;
  const canNext = Boolean(tradesData.has_more && nextCursor);

  return (
    <div className="stack">
      <TradesToolbar
        showAllCols={showAllCols}
        allCount={allCount}
        onToggleCols={() => setShowAllCols((v) => !v)}
        canPrev={canPrev}
        canNext={canNext}
        onPrev={onPrev}
        onNext={() => { if (nextCursor) onNext(nextCursor); }}
      />
      <div className="u-ov-auto u-maxh-280px">
        <table className="term-table">
          <thead><tr>{tradeCols.map((c) => <th key={c}>{c.toUpperCase()}</th>)}</tr></thead>
          <tbody>
            {trades.map((t, i) => (
              <tr key={i}>{tradeCols.map((c) => <td key={c} className="mono">{fmtBacktestVal(t[c])}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type BacktestDetailData = Awaited<ReturnType<typeof v1.backtest>>;
type BacktestMetricsData = Awaited<ReturnType<typeof v1.backtestMetrics>>;

function RunMetaBar({ runId, d }: { runId: string; d: BacktestDetailData }) {
  const deploy = () => {
    useTerminalStore.getState().setDeployDraft({
      strategy_id: String(d.config.strategy ?? ""),
      params: (d.config.params as Record<string, unknown>) ?? {},
      source_run_id: runId,
      config_hash: d.config_hash ?? undefined,
    });
    useTerminalStore.getState().setWorkspace("F1_FLEET");
  };
  return (
    <div className="mono muted fs-micro u-d-flex u-ai-center u-gap-8px u-fw-wrap">
      <span>{runId} · cfg {d.config_hash?.slice(0, 10)} · code {d.code_git_hash?.slice(0, 8)} · data {d.data_version_hash?.slice(0, 10)}</span>
      {(["trades", "equity", "metrics"] as const).map((w) => (
        <a key={w} href={v1.backtestExportUrl(runId, w)} className="u-mr-8px">CSV:{w}</a>
      ))}
      <button type="button" className="btn btn-xs btn-amber" data-testid="deploy-from-run" onClick={deploy}>
        DEPLOY THIS CONFIG
      </button>
    </div>
  );
}

function RunKpiStrip({ metrics }: { metrics: Record<string, unknown> }) {
  const scalarEntries = Object.entries(metrics).filter(([, v]) => typeof v === "number" || typeof v === "string");
  return (
    <div className="kpi-strip">
      {scalarEntries.map(([k, v]) => (
        <div className="kpi-box" key={k}>
          <div className="kpi-label">{k.replace(/_/g, " ").toUpperCase()}</div>
          <div className="kpi-val">{fmtBacktestVal(v)}</div>
        </div>
      ))}
    </div>
  );
}

function MetricsBreakdowns({ m }: { m: BacktestMetricsData }) {
  const oos = m.breakdowns.in_vs_out_of_sample;
  return (
    <>
      {(m.rejected_count ?? 0) > 0 && (
        <div className="mono amber fs-chrome">{m.rejected_count} orders rejected · {JSON.stringify(m.skipped_trades)}</div>
      )}
      {oos && (
        <div>
          <div className="muted mono fs-micro">IN-SAMPLE vs OUT-OF-SAMPLE — split {oos.split_date} ({oos.rule})</div>
          <div className="kpi-strip">
            <Segment title="IN-SAMPLE" s={oos.in_sample} />
            <Segment title="OUT-OF-SAMPLE" s={oos.out_of_sample} />
          </div>
        </div>
      )}
      <div className="grid-2">
        <Bars title="BY YEAR" data={m.breakdowns.by_year} />
        <Bars title="BY DAY OF WEEK" data={m.breakdowns.by_day_of_week} />
        <Bars title="BY MONTH" data={m.breakdowns.by_month} />
      </div>
    </>
  );
}

function RunWarnings({ warnings }: { warnings: string[] | undefined }) {
  if (!warnings || warnings.length === 0) return null;
  return (
    <div data-testid="run-warnings" className="u-bl-3px-solid-f5a524 u-pl-8px">
      {warnings.map((w, i) => <div key={i} className="mono fs-chrome">⚠ {w}</div>)}
    </div>
  );
}

function CompletedBacktestBody({
  runId,
  d,
  metrics,
  equityData,
  tradesData,
  canPrev,
  onPrev,
  onNext,
}: {
  runId: string;
  d: BacktestDetailData;
  metrics: BacktestMetricsData | undefined;
  equityData: { items: { ts: string; equity: number }[] } | undefined;
  tradesData: TradesResp | undefined;
  canPrev: boolean;
  onPrev: () => void;
  onNext: (nxt: string) => void;
}) {
  return (
    <div className="stack">
      <RunMetaBar runId={runId} d={d} />
      <RunWarnings warnings={d.warnings} />
      <RunKpiStrip metrics={d.metrics ?? {}} />
      {equityData && <EquityChart points={equityData.items} />}
      {metrics && <MetricsBreakdowns m={metrics} />}
      <AnalyticsPanel runId={runId} />
      <MonteCarloPanel runId={runId} />
      <TradesSection tradesData={tradesData} canPrev={canPrev} onPrev={onPrev} onNext={onNext} />
    </div>
  );
}

function useBacktestResultQueries(runId: string, curTradeCursor: string | undefined) {
  const detailQ = useQuery({
    queryKey: ["v1", "bt", runId],
    queryFn: () => v1.backtest(runId),
    refetchInterval: (q) => (q.state.data?.status && ACTIVE.has(q.state.data.status) ? 1_000 : false),
  });
  const done = Boolean(detailQ.data && !detailQ.data.status);
  const qc = useQueryClient();
  useEffect(() => {
    if (done) void qc.invalidateQueries({ queryKey: ["v1", "backtests"] });
  }, [done, qc]);

  const metricsQ = useQuery({ queryKey: ["v1", "bt", runId, "m"], queryFn: () => v1.backtestMetrics(runId), enabled: done });
  const equityQ = useQuery({ queryKey: ["v1", "bt", runId, "e"], queryFn: () => v1.backtestEquity(runId), enabled: done });
  const tradesQ = useQuery({
    queryKey: ["v1", "bt", runId, "t", curTradeCursor ?? ""],
    queryFn: () => v1.backtestTrades(runId, { limit: 50, cursor: curTradeCursor }),
    enabled: done,
  });
  return { detailQ, metricsQ, equityQ, tradesQ };
}

function PendingRunStatus({ runId, status, error }: { runId: string; status: string; error?: string | null }) {
  return (
    <div className="mono fs-chrome">
      RUN {runId}: <span className="amber">{status.toUpperCase()}</span>
      {error && <span className="neg"> — {error}</span>}
    </div>
  );
}

export function BacktestResults({ runId }: { runId: string }) {
  const [tradeCursorStack, setTradeCursorStack] = useState<(string | undefined)[]>([undefined]);
  const curTradeCursor = tradeCursorStack[tradeCursorStack.length - 1];
  const { detailQ, metricsQ, equityQ, tradesQ } = useBacktestResultQueries(runId, curTradeCursor);

  if (detailQ.isPending) return <Loading />;
  if (detailQ.isError) return <ErrorCard err={detailQ.error} onRetry={() => void detailQ.refetch()} />;
  const d = detailQ.data;
  if (d.status) return <PendingRunStatus runId={runId} status={d.status} error={d.error} />;

  return (
    <CompletedBacktestBody
      runId={runId}
      d={d}
      metrics={metricsQ.data}
      equityData={equityQ.data}
      tradesData={tradesQ.data}
      canPrev={tradeCursorStack.length > 1}
      onPrev={() => setTradeCursorStack((s) => s.slice(0, -1))}
      onNext={(nxt) => setTradeCursorStack((s) => [...s, nxt])}
    />
  );
}

export function ComparePanel({ ids }: { ids: string[] }) {
  const q = useQuery({ queryKey: ["v1", "bt", "cmp", ids.join(",")], queryFn: () => v1.compareBacktests(ids), enabled: ids.length >= 2 });
  if (ids.length < 2) return null;
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const keys = Array.from(new Set(q.data.items.flatMap((i) => Object.keys(i.metrics ?? {})))).filter((k) =>
    q.data.items.some((i) => ["number", "string"].includes(typeof (i.metrics ?? {})[k])),
  );
  return (
    <div className="u-ov-auto">
      <table className="term-table">
        <thead><tr><th>METRIC</th>{q.data.items.map((i) => <th key={i.run_id}>{i.run_id}</th>)}</tr></thead>
        <tbody>
          {keys.map((k) => (
            <tr key={k}><td className="mono">{k}</td>{q.data.items.map((i) => <td key={i.run_id} className="mono r">{fmtBacktestVal((i.metrics ?? {})[k])}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
