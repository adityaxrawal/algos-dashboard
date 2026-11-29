import { useCallback, useEffect, useState } from "react";
import { Play, RotateCcw } from "lucide-react";
import { api, formatError } from "../api/client";
import { EquityDrawdownChart } from "../components/charts/EquityDrawdownChart";
import { TablePanel } from "../components/terminal/TablePanel";
import { TradesTable } from "../components/terminal/TradesTable";
import { useTrackedJob } from "../hooks/useTrackedJob";
import { useTerminalStore } from "../store/terminalStore";
import type { OrbPeriodRow, OrbReport, OrbRiskTrade } from "../types/terminal";
import { fmtINR, fmtNum, fmtPct } from "../utils/format";

/** CAGR rendering per approved Q12: null -> "n.m." (never a fake 0%). */
function fmtCagr(rep: OrbReport | null | undefined): string {
  if (!rep) return "—";
  if (rep.cagr_pct == null) return rep.cagr_status === "not_meaningful" ? "n.m." : "—";
  return fmtPct(rep.cagr_pct);
}

function fmtPF(v: number | null | undefined): string {
  if (v == null) return "—";
  return Number.isFinite(v) ? fmtNum(v) : "∞";
}

type OrbTab = "results" | "periods" | "risk" | "diagnostics";

function PeriodTable({ title, rows }: { title: string; rows: OrbPeriodRow[] }) {
  return (
    <TablePanel
      title={title}
      headerRight={<span className="muted">{rows.length} ROWS</span>}
      columns={["BUCKET", { label: "TRADES", align: "r" }, { label: "NET P&L", align: "r" }, { label: "WIN %", align: "r" }]}
    >
      <tbody>
        {rows.length === 0 ? (
          <tr><td colSpan={4} className="c muted">NO DATA</td></tr>
        ) : (
          rows.map((r) => (
            <tr key={r.bucket}>
              <td className="amber">{r.bucket}</td>
              <td className="r">{fmtNum(r.n_trades, 0)}</td>
              <td className={`r ${r.net_pnl >= 0 ? "pos" : "neg"}`}>{fmtINR(r.net_pnl, 0)}</td>
              <td className="r">{fmtNum(r.win_rate_pct, 1)}</td>
            </tr>
          ))
        )}
      </tbody>
    </TablePanel>
  );
}

function RiskTable({ trades }: { trades: OrbRiskTrade[] }) {
  return (
    <TablePanel
      title="RISK & SIZING — PER TRADE (backend-computed)"
      headerRight={<span className="muted">{trades.length} TRADES</span>}
      columns={[
        "TAG", "SIDE",
        { label: "QTY", align: "r" },
        { label: "INIT RISK/UNIT", align: "r" },
        { label: "RISK BUDGET ₹", align: "r" },
        { label: "OR WIDTH", align: "r" },
        { label: "NET P&L ₹", align: "r" },
        { label: "REALIZED R", align: "r" },
      ]}
    >
      <tbody>
        {trades.length === 0 ? (
          <tr><td colSpan={8} className="c muted">NO TRADES</td></tr>
        ) : (
          trades.map((t, i) => (
            <tr key={i}>
              <td>{String(t.tag ?? "")}</td>
              <td className={t.side === "BUY" ? "pos" : "neg"}>{String(t.side ?? "")}</td>
              <td className="r">{fmtNum(t.quantity ?? null, 0)}</td>
              <td className="r">{fmtNum(t.meta_init_risk ?? null, 2)}</td>
              <td className="r">{fmtINR(t.meta_risk_inr ?? null, 0)}</td>
              <td className="r">{fmtNum(t.meta_or_width ?? null, 2)}</td>
              <td className={`r ${(t.net_pnl ?? 0) >= 0 ? "pos" : "neg"}`}>{fmtINR(t.net_pnl ?? null, 0)}</td>
              <td className="r">{fmtNum(t.realized_r ?? null, 2)}</td>
            </tr>
          ))
        )}
      </tbody>
    </TablePanel>
  );
}

export function OrbWorkspaceView() {
  const { strategySpecs, deployments, showToast } = useTerminalStore();

  // ---- runs / report state ----
  const [runs, setRuns] = useState<(OrbReport & { name: string })[]>([]);
  const [selectedRun, setSelectedRun] = useState<string>("");
  const [report, setReport] = useState<OrbReport | null>(null);
  const [equity, setEquity] = useState<{ timestamp: string; equity: number }[]>([]);
  const [trades, setTrades] = useState<Record<string, unknown>[]>([]);
  const [tab, setTab] = useState<OrbTab>("results");
  const [err, setErr] = useState<string | null>(null);

  // ---- config form ----
  const [vehicle, setVehicle] = useState<"FUTIDX" | "OPTIDX">("FUTIDX");
  const [capital, setCapital] = useState("1000000");
  const [slippageBps, setSlippageBps] = useState("3");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [runName, setRunName] = useState("");
  const [paramDrafts, setParamDrafts] = useState<Record<string, string>>({});

  const specParams = strategySpecs["s1-orb"]?.params || [];
  const deploymentCfg = deployments.find((d) => d.strategy === "s1-orb")?.config;
  const deployment = deployments.find((d) => d.strategy === "s1-orb");

  useEffect(() => {
    const out: Record<string, string> = {};
    const cfgParams = (deploymentCfg?.params || {}) as Record<string, unknown>;
    for (const p of specParams) {
      const val = cfgParams[p.name] !== undefined ? cfgParams[p.name] : p.default;
      out[p.name] = val === undefined || val === null ? "" : String(val);
    }
    setParamDrafts(out);
    if (deploymentCfg?.capital != null) setCapital(String(deploymentCfg.capital));
    if (deploymentCfg?.slippage_bps != null) setSlippageBps(String(deploymentCfg.slippage_bps));
    const syms = deploymentCfg?.symbols || [];
    if (syms.length > 0) setVehicle(syms[0].instrument === "OPTIDX" ? "OPTIDX" : "FUTIDX");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [strategySpecs, deployments]);

  const loadRuns = useCallback(async () => {
    try {
      const list = await api.orbRuns(50);
      setRuns(list);
      setErr(null);
      if (!selectedRun && list.length) setSelectedRun(list[list.length - 1].name);
    } catch (e) {
      setErr(formatError(e));
      setRuns([]);
    }
  }, [selectedRun]);

  useEffect(() => {
    void loadRuns();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    Promise.allSettled([
      api.orbReport(selectedRun),
      api.backtestEquity(selectedRun),
      api.backtestTrades(selectedRun),
    ]).then(([rep, eq, tr]) => {
      if (cancelled) return;
      setReport(rep.status === "fulfilled" ? rep.value : null);
      setEquity(eq.status === "fulfilled" ? eq.value : []);
      setTrades(tr.status === "fulfilled" ? tr.value : []);
    });
    return () => {
      cancelled = true;
    };
  }, [selectedRun]);

  const { activeJob, submitJob } = useTrackedJob({
    onCompleted: async (job) => {
      if (job.kind === "backtest") {
        await loadRuns();
        const outName = job.result?.name;
        if (typeof outName === "string" && outName) setSelectedRun(outName);
        showToast(`ORB backtest ${String(outName || "")} completed`, "ok");
      }
    },
  });

  const parseParamOverrides = (): Record<string, unknown> => {
    const parsed: Record<string, unknown> = {};
    for (const p of specParams) {
      const raw = (paramDrafts[p.name] ?? "").trim();
      if (raw === "") continue;
      if (p.type_name === "int") {
        const n = Number.parseInt(raw, 10);
        if (Number.isFinite(n)) parsed[p.name] = n;
      } else if (p.type_name === "float") {
        const n = Number.parseFloat(raw);
        if (Number.isFinite(n)) parsed[p.name] = n;
      } else if (p.type_name === "bool") {
        parsed[p.name] = raw === "true" || raw === "1";
      } else {
        parsed[p.name] = raw;
      }
    }
    return parsed;
  };

  const launchRun = () => {
    if (fromDate && toDate && fromDate > toDate) {
      showToast("FROM date must be on or before TO date", "err");
      return;
    }
    const paramOverrides = parseParamOverrides();
    const symbols = (deploymentCfg?.symbols || []).map((s) => ({
      ...s,
      instrument: vehicle,
    }));
    return submitJob(
      () =>
        api.submitBacktest({
          strategy: "s1-orb",
          timeframe: "5m",
          capital: Number(capital),
          slippage_bps: Number(slippageBps),
          from_date: fromDate || null,
          to_date: toDate || null,
          name: runName.trim() || undefined,
          ...(symbols.length > 0 ? { symbols } : {}),
          ...(Object.keys(paramOverrides).length > 0 ? { params: paramOverrides } : {}),
        }),
      "ORB backtest job {id} queued",
    );
  };

  const skipped = report?.skipped_trades || {};
  const skipRows = Object.entries(skipped).filter(([, v]) => Number(v) > 0);
  const charges = report?.charge_totals_inr || {};
  const monthly = report?.monthly_returns || [];
  const riskTrades = report?.risk_sizing?.per_trade || [];

  const runPicker = (
    <div className="bt-picker" style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
      <span className="mono muted" style={{ fontSize: "var(--fs-chrome)" }}>SAVED RUN:</span>
      <select className="select" value={selectedRun} onChange={(e) => setSelectedRun(e.target.value)}>
        {runs.length === 0 ? (
          <option value="">NO ORB RUNS</option>
        ) : (
          runs.map((r) => (
            <option key={r.name} value={r.name}>{r.name}</option>
          ))
        )}
      </select>
      <button className="btn btn-xs" onClick={() => void loadRuns()}>
        <RotateCcw size={12} /> REFRESH LIST
      </button>
      {err && <span className="mono neg" style={{ fontSize: "var(--fs-micro)" }}>{err}</span>}
    </div>
  );

  return (
    <div className="view-backtest">
      {/* ---- SECTION 1 · BACKTESTING (runner) ---- */}
      <div className="panel panel--form">
        <div className="panel-head">
          <span>S1 ORB — BACKTESTING</span>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            {report?.is_modelled && (
              <span className="badge badge-live">MODELLED (BS OPTION PREMIUMS — EXCLUDED FROM DEPLOY GATE)</span>
            )}
            {activeJob && <span className="badge badge-cyan">JOB {activeJob.progress}%</span>}
          </div>
        </div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "flex-end" }}>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              VEHICLE
              <select className="select" style={{ display: "block" }} value={vehicle} onChange={(e) => setVehicle(e.target.value as "FUTIDX" | "OPTIDX")}>
                <option value="FUTIDX">FUTURES (FUTIDX)</option>
                <option value="OPTIDX">OPTIONS (modelled ATM CE/PE)</option>
              </select>
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              CAPITAL ₹
              <input className="input" style={{ display: "block" }} value={capital} onChange={(e) => setCapital(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              FILL SLIPPAGE (BPS)
              <input className="input" style={{ display: "block" }} value={slippageBps} onChange={(e) => setSlippageBps(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              FROM
              <input className="input" type="date" style={{ display: "block" }} value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              TO
              <input className="input" type="date" style={{ display: "block" }} value={toDate} onChange={(e) => setToDate(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              RUN NAME
              <input className="input" style={{ display: "block" }} value={runName} onChange={(e) => setRunName(e.target.value)} placeholder="auto" />
            </label>
            <button className="btn btn-primary" onClick={launchRun}>
              <Play size={12} /> RUN ORB BACKTEST
            </button>
          </div>
          <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
            SYMBOLS: {(deploymentCfg?.symbols || []).map((s) => `${s.symbol}(${s.lot_size}/lot)`).join(", ") || "FROM config/s1-orb.json"} ·
            PARAM OVERRIDES BELOW APPLY ON TOP OF THE CONFIG · ALL METRICS SERVED BY THE BACKEND (orb/analytics.py)
          </div>
          {specParams.length > 0 && (
            <details>
              <summary className="mono amber" style={{ fontSize: "var(--fs-micro)", cursor: "pointer" }}>
                STRATEGY PARAMETERS ({specParams.length})
              </summary>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 6, marginTop: 6 }}>
                {specParams.map((p) => (
                  <label key={p.name} className="mono" style={{ fontSize: "var(--fs-micro)" }} title={p.description}>
                    {p.name}
                    <input
                      className="input"
                      style={{ display: "block" }}
                      value={paramDrafts[p.name] ?? ""}
                      onChange={(e) => setParamDrafts((d) => ({ ...d, [p.name]: e.target.value }))}
                    />
                  </label>
                ))}
              </div>
            </details>
          )}
        </div>
      </div>

      {/* ---- SECTION 2 · tabs ---- */}
      <div className="tab-bar">
        {([
          ["results", "RESULTS"],
          ["periods", "PERIODS"],
          ["risk", "RISK & SIZING"],
          ["diagnostics", "DIAGNOSTICS"],
        ] as [OrbTab, string][]).map(([t, label]) => (
          <button key={t} className={`tab-btn ${tab === t ? "active" : ""}`} onClick={() => setTab(t)}>
            {label}
          </button>
        ))}
      </div>

      {/* ---- SECTION 3 · results body (scroll column, fixed-height tiles) ---- */}
      {tab === "results" && (
        <div className="view-backtest-body">
          {runPicker}

          <div className="bt-runs tile-col">
            <TablePanel
              title="ORB RUNS (BACKEND ANALYTICS REPORTS)"
              headerRight={<span className="muted">{runs.length} RUNS</span>}
              columns={[
                "RUN", "VEHICLE", { label: "TRADES", align: "r" }, { label: "RETURN %", align: "r" },
                { label: "CAGR", align: "r" }, { label: "MAX DD %", align: "r" },
                { label: "WIN %", align: "r" }, { label: "PF", align: "r" }, { label: "", align: "r" },
              ]}
            >
              <tbody>
                {runs.length === 0 ? (
                  <tr><td colSpan={9} className="c muted">NO ORB RUNS YET — LAUNCH ONE IN BACKTESTING ABOVE</td></tr>
                ) : (
                  runs.map((r) => (
                    <tr key={r.name}>
                      <td className="amber">{r.name}</td>
                      <td>{r.vehicle === "option" ? "OPTION*" : "FUTURE"}</td>
                      <td className="r">{fmtNum(r.n_trades ?? null, 0)}</td>
                      <td className={`r ${(r.total_return_pct ?? 0) >= 0 ? "pos" : "neg"}`}>{fmtPct(r.total_return_pct)}</td>
                      <td className="r">{fmtCagr(r)}</td>
                      <td className="r neg">{fmtNum(r.max_drawdown_pct ?? null, 2)}</td>
                      <td className="r">{fmtNum(r.win_rate_pct ?? null, 1)}</td>
                      <td className="r">{fmtPF(r.profit_factor)}</td>
                      <td className="r">
                        <button className="btn btn-xs" onClick={() => setSelectedRun(r.name)}>LOAD</button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </TablePanel>
          </div>

          {report && (
            <>
              <div className="kpi-strip bt-kpis">
                <div className="kpi-box">
                  <div className="kpi-label">RETURN / CAGR</div>
                  <div className={`kpi-val ${(report.total_return_pct ?? 0) >= 0 ? "pos" : "neg"}`}>{fmtPct(report.total_return_pct)}</div>
                  <div className="kpi-sub">CAGR {fmtCagr(report)}{report.cagr_status === "not_meaningful" ? " (SPAN < 30D)" : ""}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">ABSOLUTE P&L</div>
                  <div className={`kpi-val ${(report.absolute_pnl_inr ?? 0) >= 0 ? "pos" : "neg"}`}>{fmtINR(report.absolute_pnl_inr, 0)}</div>
                  <div className="kpi-sub">FINAL {fmtINR(report.final_equity, 0)}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">MAX DRAWDOWN</div>
                  <div className="kpi-val neg">{fmtNum(report.max_drawdown_pct, 2)}%</div>
                  <div className="kpi-sub">{fmtINR(report.max_drawdown_inr, 0)}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">WIN RATE / PF</div>
                  <div className="kpi-val">{fmtNum(report.win_rate_pct, 1)}%</div>
                  <div className="kpi-sub">PF {fmtPF(report.profit_factor)} · PAYOFF {fmtPF(report.payoff_ratio)}</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">TRADES / COSTS</div>
                  <div className="kpi-val">{report.n_trades}</div>
                  <div className="kpi-sub">COSTS {fmtINR(report.total_costs_inr, 0)} · DRAG {fmtNum(report.cost_drag_pct, 2)}%</div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">SHARPE / SORTINO</div>
                  <div className="kpi-val cyan">{fmtNum(report.sharpe ?? null)}</div>
                  <div className="kpi-sub">SORTINO {fmtNum(report.sortino ?? null)}</div>
                </div>
              </div>

              <div className="panel bt-chart">
                <div className="panel-head">
                  <span>EQUITY CURVE & DRAWDOWN — {selectedRun}</span>
                  <span className="muted">{report.symbols?.join(", ") ?? ""} · {String(report.vehicle ?? "future").toUpperCase()}</span>
                </div>
                <div className="panel-body chart-fill" style={{ padding: 0 }}>
                  <EquityDrawdownChart series={equity} trades={trades} showTradeMarkers />
                </div>
              </div>

              <div className="bt-trades tile-col">
                <div className="panel" style={{ display: "flex", flexDirection: "column", minHeight: 0, height: "100%" }}>
                  <div className="panel-head">
                    <span>TRADE HISTORY (ENTRY / EXIT / SL ATTRIBUTION)</span>
                    <span className="muted">{trades.length} ROUND TURNS</span>
                  </div>
                  <div className="table-wrap" style={{ flex: 1, minHeight: 0 }}>
                    <table className="term-table">
                      <TradesTable trades={trades} detailed showTs showReason emptyText="NO TRADES FOR THIS RUN" />
                    </table>
                  </div>
                </div>
              </div>
            </>
          )}
        </div>
      )}

      {/* ---- SECTION 3 · periods / risk / diagnostics (scroll columns) ---- */}
      {tab === "periods" && (
        <div className="view-backtest-scroll">
          {runPicker}
          {report && (
            <>
              <PeriodTable title="BY YEAR" rows={report.by_year} />
              <PeriodTable title="BY MONTH" rows={report.by_month} />
              <TablePanel
                title="MONTHLY RETURNS (END-OF-MONTH EQUITY)"
                headerRight={<span className="muted">{monthly.length} MONTHS</span>}
                columns={["MONTH", { label: "ENDING EQUITY", align: "r" }, { label: "RETURN %", align: "r" }]}
              >
                <tbody>
                  {monthly.length === 0 ? (
                    <tr><td colSpan={3} className="c muted">NO DATA</td></tr>
                  ) : (
                    monthly.map((m) => (
                      <tr key={m.month}>
                        <td className="amber">{m.month}</td>
                        <td className="r">{fmtINR(m.ending_equity, 0)}</td>
                        <td className={`r ${m.return_pct >= 0 ? "pos" : "neg"}`}>{fmtPct(m.return_pct)}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </TablePanel>
              <PeriodTable title="BY DAY" rows={report.by_day} />
            </>
          )}
        </div>
      )}

      {tab === "risk" && (
        <div className="view-backtest-scroll">
          {runPicker}
          {report && (
            <>
              <div className="panel">
                <div className="panel-head"><span>REALIZED R SUMMARY</span></div>
                <div className="panel-body mono" style={{ display: "flex", gap: 24, fontSize: "var(--fs-micro)" }}>
                  <span>AVG REALIZED R: <b>{fmtNum(report.risk_sizing?.avg_realized_r ?? null, 2)}</b></span>
                  <span>TOTAL REALIZED R: <b>{fmtNum(report.risk_sizing?.total_realized_r ?? null, 2)}</b></span>
                  <span>EXPECTANCY: <b>{fmtINR(report.expectancy_inr, 0)}</b></span>
                  <span>AVG WIN: <b>{fmtINR(report.avg_win_inr, 0)}</b></span>
                  <span>AVG LOSS: <b>{fmtINR(report.avg_loss_inr, 0)}</b></span>
                  <span>STREAKS: <b>{report.max_consec_wins}W / {report.max_consec_losses}L</b></span>
                </div>
              </div>
              <RiskTable trades={riskTrades} />
            </>
          )}
        </div>
      )}

      {tab === "diagnostics" && (
        <div className="view-backtest-scroll">
          {runPicker}
          {report && (
            <>
              <TablePanel
                title="SKIP ATTRIBUTION (PER FILTER)"
                headerRight={<span className="muted">{skipRows.length} FILTERS TRIPPED</span>}
                columns={["FILTER", { label: "SKIPPED", align: "r" }]}
              >
                <tbody>
                  {skipRows.length === 0 ? (
                    <tr><td colSpan={2} className="c muted">NO SKIPS RECORDED</td></tr>
                  ) : (
                    skipRows.map(([k, v]) => (
                      <tr key={k}><td>{k.replace("skipped_", "").toUpperCase()}</td><td className="r">{fmtNum(Number(v), 0)}</td></tr>
                    ))
                  )}
                </tbody>
              </TablePanel>
              <TablePanel
                title="TRANSACTION COSTS (BUDGET-2026 SCHEDULE)"
                columns={["CHARGE", { label: "TOTAL ₹", align: "r" }]}
              >
                <tbody>
                  {Object.keys(charges).length === 0 ? (
                    <tr><td colSpan={2} className="c muted">NO DATA</td></tr>
                  ) : (
                    Object.entries(charges).map(([k, v]) => (
                      <tr key={k}><td>{k.toUpperCase()}</td><td className="r">{fmtINR(Number(v), 0)}</td></tr>
                    ))
                  )}
                  <tr><td className="amber">TURNOVER</td><td className="r">{fmtINR(report.turnover_inr, 0)}</td></tr>
                </tbody>
              </TablePanel>
              <TablePanel
                title="DATA QUALITY (PRE-RUN VALIDATION)"
                columns={["SYMBOL", "BARS", "SESSIONS", "SHORT SESSIONS", "DUP TS", "STATUS"]}
              >
                <tbody>
                  {(report.data_reports || []).length === 0 ? (
                    <tr><td colSpan={6} className="c muted">NO DATA</td></tr>
                  ) : (
                    (report.data_reports || []).map((d) => (
                      <tr key={String(d.symbol)}>
                        <td className="amber">{String(d.symbol)}</td>
                        <td className="r">{String(d.n_bars)}</td>
                        <td className="r">{String(d.n_sessions)}</td>
                        <td className="r">{String(d.sessions_short)}</td>
                        <td className="r">{String(d.duplicate_ts)}</td>
                        <td>{d.ok ? <span className="badge badge-pos">OK</span> : <span className="badge badge-neg">ISSUES</span>}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </TablePanel>
              <div className="panel">
                <div className="panel-head">
                  <span>EXECUTION STATUS (READ-ONLY — START/STOP LIVES IN FLEET)</span>
                </div>
                <div className="panel-body mono" style={{ display: "flex", gap: 24, fontSize: "var(--fs-micro)" }}>
                  <span>DEPLOYMENT: <b>{deployment ? `${deployment.status?.toUpperCase?.() ?? "?"}` : "NOT STARTED"}</b></span>
                  <span>MODE: <b>{deployment?.mode?.toUpperCase?.() ?? "—"}</b></span>
                  <span>DAILY P&L: <b>{deployment?.heartbeat?.daily_pnl != null ? fmtINR(deployment.heartbeat.daily_pnl, 0) : "—"}</b></span>
                  <span>CONFIG: <b>config/s1-orb.json</b></span>
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
