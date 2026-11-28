import { useCallback, useEffect, useState } from "react";
import { Download, GitCompare, Play, ShieldCheck } from "lucide-react";
import { api } from "../api/client";
import { EquityDrawdownChart } from "../components/charts/EquityDrawdownChart";
import { TablePanel } from "../components/terminal/TablePanel";
import { TradesTable } from "../components/terminal/TradesTable";
import { useTrackedJob } from "../hooks/useTrackedJob";
import { useTerminalStore } from "../store/terminalStore";
import type { BacktestContext, BacktestSummary } from "../types/terminal";
import { fmtINR, fmtNum, fmtPct } from "../utils/format";

function shiftIsoDate(anchorIso: string, monthsBack: number): string {
  const d = new Date(`${anchorIso}T00:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() - monthsBack);
  return d.toISOString().slice(0, 10);
}

export function BacktestLabView() {
  const {
    backtestNames,
    backtestSummaries,
    validations,
    comparison,
    refreshBacktests,
    setWorkspace,
    showToast,
  } = useTerminalStore();

  const [strategy, setStrategy] = useState("s1-orb");
  const [timeframe, setTimeframe] = useState("5m");
  const [capital, setCapital] = useState("300000");
  const [slippageBps, setSlippageBps] = useState("5");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [runName, setRunName] = useState("");
  const [useDemo, setUseDemo] = useState(false);
  const [ctx, setCtx] = useState<BacktestContext | null>(null);

  const [selectedRun, setSelectedRun] = useState<string>("");
  const [equity, setEquity] = useState<{ timestamp: string; equity: number }[]>([]);
  const [trades, setTrades] = useState<Record<string, unknown>[]>([]);
  const [subTab, setSubTab] = useState<"tearsheet" | "compare" | "validation">("tearsheet");

  const loadContext = useCallback(async (strat: string, tf: string) => {
    try {
      const next = await api.backtestContext(strat, tf);
      setCtx(next);
      if (!next.has_data && next.demo_available) {
        setUseDemo(true);
      } else if (next.has_data) {
        setUseDemo(false);
      }
      if (next.min_date && next.max_date) {
        setFromDate(next.min_date);
        setToDate(next.max_date);
      } else {
        setFromDate("");
        setToDate("");
      }
    } catch {
      setCtx(null);
    }
  }, []);

  useEffect(() => {
    refreshBacktests();
  }, []);

  useEffect(() => {
    loadContext(strategy, timeframe);
  }, [strategy, timeframe, loadContext]);

  useEffect(() => {
    if (!selectedRun && backtestNames.length) {
      setSelectedRun(backtestNames[backtestNames.length - 1]);
    }
  }, [backtestNames, selectedRun]);

  useEffect(() => {
    if (!selectedRun) return;
    Promise.allSettled([api.backtestEquity(selectedRun), api.backtestTrades(selectedRun)]).then(
      ([eq, tr]) => {
        setEquity(eq.status === "fulfilled" ? eq.value : []);
        setTrades(tr.status === "fulfilled" ? tr.value : []);
      }
    );
  }, [selectedRun]);

  const { activeJob, trackedJob, submitJob } = useTrackedJob({
    onCompleted: async (job) => {
      if (job.kind === "strategy_fetch" || job.kind === "data_fetch" || job.kind === "demo_populate") {
        await loadContext(strategy, timeframe);
        showToast("Market bars updated in BarStore", "ok");
      } else if (job.kind === "backtest") {
        await refreshBacktests();
        const outName = job.result?.name;
        if (typeof outName === "string" && outName) setSelectedRun(outName);
        setSubTab("tearsheet");
        showToast(`Backtest ${String(outName || "")} completed`, "ok");
      } else if (job.kind === "compare") {
        await refreshBacktests();
        setSubTab("compare");
        showToast("Strategy comparison completed", "ok");
      } else if (job.kind === "validate") {
        await refreshBacktests();
        setSubTab("validation");
        showToast("Walk-forward validation completed", "ok");
      }
    },
  });

  const summary: BacktestSummary | undefined = selectedRun ? backtestSummaries[selectedRun] : undefined;

  const applyPreset = (monthsBack: number | null) => {
    if (monthsBack === null) {
      setFromDate(ctx?.min_date || "");
      setToDate(ctx?.max_date || "");
      return;
    }
    const end = ctx?.max_date || new Date().toISOString().slice(0, 10);
    const start = shiftIsoDate(end, monthsBack);
    setFromDate(ctx?.min_date && start < ctx.min_date ? ctx.min_date : start);
    setToDate(end);
  };

  const checkDateOrder = () => {
    if (fromDate && toDate && fromDate > toDate) {
      showToast("FROM date must be on or before TO date", "err");
      return false;
    }
    return true;
  };

  const launchBacktest = () => {
    if (!checkDateOrder()) return;
    return submitJob(
      () =>
        api.submitBacktest({
          strategy,
          timeframe,
          capital: Number(capital),
          slippage_bps: Number(slippageBps),
          from_date: fromDate || null,
          to_date: toDate || null,
          name: runName.trim() || undefined,
          use_demo: useDemo,
        }),
      "Backtest job {id} queued",
    );
  };

  const launchCompare = () => {
    if (!checkDateOrder()) return;
    return submitJob(
      () =>
        api.submitCompare({
          timeframe,
          capital: Number(capital),
          slippage_bps: Number(slippageBps),
          from_date: fromDate || null,
          to_date: toDate || null,
        }),
      "Compare job {id} queued",
      () => setSubTab("compare"),
    );
  };

  const launchValidate = () => {
    if (!checkDateOrder()) return;
    return submitJob(
      () =>
        api.submitValidate({
          strategy,
          timeframe,
          capital: Number(capital),
          slippage_bps: Number(slippageBps),
          from_date: fromDate || null,
          to_date: toDate || null,
        }),
      "Validation job {id} queued",
      () => setSubTab("validation"),
    );
  };

  const launchDemoPopulate = () =>
    submitJob(() => api.submitDemoPopulate(), "Populating synthetic DEMO-* bars ({id})...");

  const launchStrategyFetch = () =>
    submitJob(
      () =>
        api.submitStrategyDataFetch({
          strategy,
          timeframe,
          from_date: fromDate || null,
          to_date: toDate || null,
        }),
      `Fetching ${timeframe} bars for ${strategy} ({id})...`,
    );

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {/* Runner Controls */}
      <div className="panel">
        <div className="panel-head">
          <span>BACKTEST &amp; VALIDATION LAB</span>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            {ctx && (
              <span className={`badge ${ctx.has_data ? "badge-pos" : "badge-neg"}`}>
                {ctx.has_data
                  ? `DATA ${ctx.min_date} → ${ctx.max_date} (${ctx.available_symbols.length}/${ctx.symbols.length} SYMS)`
                  : `NO ${timeframe.toUpperCase()} BARS IN STORE`}
              </span>
            )}
            {activeJob && (
              <span className="badge badge-cyan">
                JOB {activeJob.kind.toUpperCase()} {activeJob.progress}%
              </span>
            )}
          </div>
        </div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "flex-end" }}>
            <label className="mono" style={{ fontSize: 10 }}>
              STRATEGY
              <select
                className="select"
                style={{ display: "block" }}
                value={strategy}
                onChange={(e) => {
                  const s = e.target.value;
                  setStrategy(s);
                  setTimeframe(s === "s3-momentum" || s === "s5-squeeze" ? "daily" : "5m");
                }}
              >
                <option value="s1-orb">s1-orb</option>
                <option value="s2-vwap">s2-vwap</option>
                <option value="s3-momentum">s3-momentum</option>
                <option value="s4-gap">s4-gap</option>
                <option value="s5-squeeze">s5-squeeze</option>
              </select>
            </label>
            <label className="mono" style={{ fontSize: 10 }}>
              TIMEFRAME
              <select className="select" style={{ display: "block" }} value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
                <option value="5m">5m</option>
                <option value="1m">1m</option>
                <option value="daily">daily</option>
              </select>
            </label>
            <label className="mono" style={{ fontSize: 10 }}>
              CAPITAL
              <input className="input" style={{ display: "block", width: 95 }} value={capital} onChange={(e) => setCapital(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: 10 }}>
              SLIP (BPS)
              <input className="input" style={{ display: "block", width: 70 }} value={slippageBps} onChange={(e) => setSlippageBps(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: 10 }}>
              FROM
              <input
                className="input"
                type="date"
                min={ctx?.min_date ?? undefined}
                max={toDate || ctx?.max_date || undefined}
                style={{ display: "block" }}
                value={fromDate}
                onChange={(e) => setFromDate(e.target.value)}
              />
            </label>
            <label className="mono" style={{ fontSize: 10 }}>
              TO
              <input
                className="input"
                type="date"
                min={fromDate || ctx?.min_date || undefined}
                max={ctx?.max_date ?? undefined}
                style={{ display: "block" }}
                value={toDate}
                onChange={(e) => setToDate(e.target.value)}
              />
            </label>
            <label className="mono" style={{ fontSize: 10 }}>
              RUN NAME (OPT)
              <input
                className="input"
                placeholder="auto"
                style={{ display: "block", width: 130 }}
                value={runName}
                onChange={(e) => setRunName(e.target.value)}
              />
            </label>
            <button className="btn btn-amber" onClick={launchBacktest} disabled={Boolean(activeJob)}>
              <Play size={11} /> RUN BACKTEST
            </button>
            <button className="btn" onClick={launchCompare} disabled={Boolean(activeJob)}>
              <GitCompare size={11} /> COMPARE ALL
            </button>
            <button className="btn btn-pos" onClick={launchValidate} disabled={Boolean(activeJob)}>
              <ShieldCheck size={11} /> WALK-FORWARD VALIDATE
            </button>
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
            <span className="mono muted" style={{ fontSize: 10 }}>RANGE PRESETS:</span>
            <button className="btn btn-xs" onClick={() => applyPreset(null)} disabled={!ctx?.has_data}>ALL</button>
            <button className="btn btn-xs" onClick={() => applyPreset(1)}>1M</button>
            <button className="btn btn-xs" onClick={() => applyPreset(3)}>3M</button>
            <button className="btn btn-xs" onClick={() => applyPreset(12)}>1Y</button>
            <button className="btn btn-xs" onClick={() => { setFromDate(""); setToDate(""); }}>CLEAR</button>
            {ctx?.demo_available && (
              <label className="mono" style={{ fontSize: 10, display: "flex", alignItems: "center", gap: 4, marginLeft: 8, cursor: "pointer" }}>
                <input type="checkbox" checked={useDemo} onChange={(e) => setUseDemo(e.target.checked)} />
                <span>USE DEMO BARS</span>
                {useDemo && <span className="pill">DEMO</span>}
              </label>
            )}

            {ctx && (!ctx.has_data || ctx.missing_symbols.length > 0) && (
              <>
                <span className="mono neg" style={{ fontSize: 10, marginLeft: 8 }}>
                  MISSING BARS: {ctx.missing_symbols.join(", ") || ctx.symbols.join(", ")}
                </span>
                {ctx.has_dhan_credentials && (
                  <button className="btn btn-xs btn-amber" onClick={launchStrategyFetch} disabled={Boolean(activeJob)}>
                    <Download size={10} /> FETCH {strategy.toUpperCase()} BARS
                  </button>
                )}
                <button className="btn btn-xs" onClick={launchDemoPopulate} disabled={Boolean(activeJob)}>
                  LOAD DEMO BARS
                </button>
                <button className="btn btn-xs" onClick={() => setWorkspace("F6_DATA")}>
                  OPEN DATA PIPELINE
                </button>
              </>
            )}
          </div>

          {trackedJob && (
            <div
              className="mono"
              style={{
                fontSize: 10,
                padding: "4px 8px",
                border: `1px solid ${trackedJob.status === "failed" ? "var(--neg)" : "var(--border)"}`,
                background: "#000",
                color: trackedJob.status === "failed" ? "var(--neg)" : trackedJob.status === "completed" ? "var(--pos)" : "var(--cyan)",
              }}
            >
              JOB {trackedJob.job_id} [{trackedJob.kind.toUpperCase()}] · {trackedJob.status.toUpperCase()} ({trackedJob.progress}%)
              {" — "}
              {trackedJob.error || trackedJob.logs[trackedJob.logs.length - 1] || ""}
            </div>
          )}
        </div>
      </div>

      {/* Sub-tabs */}
      <div className="tab-bar">
        <button className={`tab-btn ${subTab === "tearsheet" ? "active" : ""}`} onClick={() => setSubTab("tearsheet")}>
          TEARSHEET
        </button>
        <button className={`tab-btn ${subTab === "compare" ? "active" : ""}`} onClick={() => setSubTab("compare")}>
          STRATEGY COMPARISON ({comparison.length})
        </button>
        <button className={`tab-btn ${subTab === "validation" ? "active" : ""}`} onClick={() => setSubTab("validation")}>
          WALK-FORWARD &amp; STRESS ({validations.length})
        </button>
      </div>

      {subTab === "tearsheet" && (
        <>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span className="mono muted" style={{ fontSize: 11 }}>SAVED RUN:</span>
            <select className="select" value={selectedRun} onChange={(e) => setSelectedRun(e.target.value)}>
              {backtestNames.length === 0 ? (
                <option value="">NO SAVED BACKTESTS</option>
              ) : (
                backtestNames.map((n) => (
                  <option key={n} value={n}>{n}</option>
                ))
              )}
            </select>
            <button className="btn btn-xs" onClick={refreshBacktests}>REFRESH LIST</button>
          </div>

          <div className="kpi-strip">
            <div className="kpi-box">
              <div className="kpi-label">RETURN / CAGR</div>
              <div className={`kpi-val ${(summary?.total_return_pct ?? 0) >= 0 ? "pos" : "neg"}`}>
                {fmtPct(summary?.total_return_pct)}
              </div>
              <div className="kpi-sub">CAGR {fmtPct(summary?.cagr_pct)}</div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">SHARPE / SORTINO</div>
              <div className="kpi-val cyan">{fmtNum(summary?.sharpe)}</div>
              <div className="kpi-sub">SORTINO {fmtNum(summary?.sortino)}</div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">MAX DRAWDOWN</div>
              <div className="kpi-val neg">{fmtNum(summary?.max_drawdown_pct)}%</div>
              <div className="kpi-sub">{fmtINR(summary?.max_drawdown_inr)}</div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">WIN RATE / PF</div>
              <div className="kpi-val">{fmtNum(summary?.win_rate_pct, 1)}%</div>
              <div className="kpi-sub">
                PF{" "}
                {summary == null
                  ? "—"
                  : summary.profit_factor === Infinity || (summary.profit_factor == null && (summary.n_trades ?? 0) > 0)
                    ? "∞"
                    : fmtNum(summary.profit_factor)}
              </div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">TRADES / COSTS</div>
              <div className="kpi-val">{summary?.n_trades ?? "—"}</div>
              <div className="kpi-sub">COSTS {fmtINR(summary?.total_costs_inr)}</div>
            </div>
          </div>

          <div className="panel">
            <div className="panel-head"><span>EQUITY CURVE ({selectedRun || "—"})</span></div>
            <div className="panel-body" style={{ padding: 0 }}>
              <EquityDrawdownChart series={equity} height={240} />
            </div>
          </div>

          <TablePanel title={`BACKTEST TRADES (${trades.length})`}>
            <TradesTable trades={trades.slice(-100).reverse()} showReason />
          </TablePanel>
        </>
      )}

      {subTab === "compare" && (
        <div className="panel">
          <div className="panel-head"><span>LATEST STRATEGY COMPARISON</span></div>
          <div className="table-wrap">
            <table className="term-table">
              <thead>
                <tr>
                  {comparison[0] ? Object.keys(comparison[0]).map((k) => <th key={k}>{k}</th>) : <th>NO COMPARISON DATA</th>}
                </tr>
              </thead>
              <tbody>
                {comparison.map((row, i) => (
                  <tr key={i}>
                    {Object.values(row).map((v, j) => (
                      <td key={j}>{typeof v === "number" ? fmtNum(v) : String(v ?? "—")}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {subTab === "validation" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {validations.length === 0 ? (
            <div className="panel panel-body mono muted">No validation reports saved yet.</div>
          ) : (
            validations.map((v) => (
              <div className="panel" key={v.name}>
                <div className="panel-head">
                  <span>{v.name}</span>
                  <span className={`badge ${v.verdict === "PASS" ? "badge-pos" : v.verdict === "WARN" ? "badge-live" : "badge-neg"}`}>
                    {v.verdict}
                  </span>
                </div>
                <div className="panel-body">
                  <pre className="mono" style={{ margin: 0, fontSize: 10, maxHeight: 220, overflow: "auto", color: "var(--text-primary)" }}>
                    {JSON.stringify(v, null, 2)}
                  </pre>
                </div>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
