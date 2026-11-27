import { useEffect, useState } from "react";
import { Play, ShieldCheck, GitCompare } from "lucide-react";
import { api } from "../api/client";
import { EquityDrawdownChart } from "../components/charts/EquityDrawdownChart";
import { useTerminalStore } from "../store/terminalStore";
import type { BacktestSummary } from "../types/terminal";
import { fmtINR, fmtNum, fmtPct } from "../utils/format";

export function BacktestLabView() {
  const {
    backtestNames,
    backtestSummaries,
    validations,
    comparison,
    jobs,
    refreshBacktests,
    showToast,
  } = useTerminalStore();

  const [strategy, setStrategy] = useState("s1-orb");
  const [timeframe, setTimeframe] = useState("5m");
  const [capital, setCapital] = useState("300000");
  const [slippageBps, setSlippageBps] = useState("5");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [selectedRun, setSelectedRun] = useState<string>("");
  const [equity, setEquity] = useState<{ timestamp: string; equity: number }[]>([]);
  const [trades, setTrades] = useState<Record<string, unknown>[]>([]);
  const [subTab, setSubTab] = useState<"tearsheet" | "compare" | "validation">("tearsheet");

  useEffect(() => {
    refreshBacktests();
  }, []);

  useEffect(() => {
    if (!selectedRun && backtestNames.length) {
      setSelectedRun(backtestNames[backtestNames.length - 1]);
    }
  }, [backtestNames]);

  useEffect(() => {
    if (!selectedRun) return;
    Promise.allSettled([api.backtestEquity(selectedRun), api.backtestTrades(selectedRun)]).then(
      ([eq, tr]) => {
        setEquity(eq.status === "fulfilled" ? eq.value : []);
        setTrades(tr.status === "fulfilled" ? tr.value : []);
      }
    );
  }, [selectedRun]);

  const summary: BacktestSummary | undefined = selectedRun ? backtestSummaries[selectedRun] : undefined;
  const activeJob = jobs.find((j) => j.status === "running" || j.status === "queued");

  const launchBacktest = async () => {
    try {
      const job = await api.submitBacktest({
        strategy,
        timeframe,
        capital: Number(capital),
        slippage_bps: Number(slippageBps),
        from_date: fromDate || null,
        to_date: toDate || null,
      });
      showToast(`Backtest job ${job.job_id} queued`, "info");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const launchCompare = async () => {
    try {
      const job = await api.submitCompare({ timeframe, capital: Number(capital) });
      showToast(`Compare job ${job.job_id} queued`, "info");
      setSubTab("compare");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const launchValidate = async () => {
    try {
      const job = await api.submitValidate({ strategy });
      showToast(`Validation job ${job.job_id} queued`, "info");
      setSubTab("validation");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {/* Runner Controls */}
      <div className="panel">
        <div className="panel-head">
          <span>BACKTEST &amp; VALIDATION LAB</span>
          {activeJob && (
            <span className="badge badge-cyan">
              JOB {activeJob.kind.toUpperCase()} {activeJob.progress}%
            </span>
          )}
        </div>
        <div className="panel-body" style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "flex-end" }}>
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
            <input className="input" type="date" style={{ display: "block" }} value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
          </label>
          <label className="mono" style={{ fontSize: 10 }}>
            TO
            <input className="input" type="date" style={{ display: "block" }} value={toDate} onChange={(e) => setToDate(e.target.value)} />
          </label>
          <button className="btn btn-amber" onClick={launchBacktest}>
            <Play size={11} /> RUN BACKTEST
          </button>
          <button className="btn" onClick={launchCompare}>
            <GitCompare size={11} /> COMPARE ALL
          </button>
          <button className="btn btn-pos" onClick={launchValidate}>
            <ShieldCheck size={11} /> WALK-FORWARD VALIDATE
          </button>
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
            <span className="mono muted">SAVED RUN:</span>
            <select className="select" value={selectedRun} onChange={(e) => setSelectedRun(e.target.value)}>
              {backtestNames.map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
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
              <div className="kpi-sub">PF {summary?.profit_factor != null ? fmtNum(summary.profit_factor) : "∞"}</div>
            </div>
            <div className="kpi-box">
              <div className="kpi-label">TRADES / COSTS</div>
              <div className="kpi-val">{summary?.n_trades ?? 0}</div>
              <div className="kpi-sub">COSTS {fmtINR(summary?.total_costs)}</div>
            </div>
          </div>

          <div className="panel">
            <div className="panel-head"><span>EQUITY CURVE ({selectedRun || "—"})</span></div>
            <div className="panel-body" style={{ padding: 0 }}>
              <EquityDrawdownChart series={equity} height={240} />
            </div>
          </div>

          <div className="panel">
            <div className="panel-head"><span>BACKTEST TRADES ({trades.length})</span></div>
            <div className="table-wrap" style={{ maxHeight: 240 }}>
              <table className="term-table">
                <thead>
                  <tr>
                    <th>SYMBOL</th>
                    <th>SIDE</th>
                    <th className="r">QTY</th>
                    <th className="r">ENTRY</th>
                    <th className="r">EXIT</th>
                    <th className="r">NET P&amp;L</th>
                    <th>REASON</th>
                  </tr>
                </thead>
                <tbody>
                  {trades.slice(-100).reverse().map((t, i) => (
                    <tr key={i}>
                      <td className="amber">{String(t.symbol || "")}</td>
                      <td className={t.side === "BUY" ? "pos" : "neg"}>{String(t.side || "")}</td>
                      <td className="r">{String(t.quantity || "")}</td>
                      <td className="r">{fmtNum(Number(t.entry_price))}</td>
                      <td className="r">{fmtNum(Number(t.exit_price))}</td>
                      <td className={`r ${Number(t.net_pnl) >= 0 ? "pos" : "neg"}`}>{fmtINR(Number(t.net_pnl))}</td>
                      <td className="muted">{String(t.reason || "")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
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
