import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle, Download, GitCompare, Play, RotateCcw, ShieldCheck, Sliders } from "lucide-react";
import { api, formatError } from "../api/client";
import { EquityDrawdownChart } from "../components/charts/EquityDrawdownChart";
import { InstrumentSelector } from "../components/terminal/InstrumentSelector";
import { TablePanel } from "../components/terminal/TablePanel";
import { TradesTable } from "../components/terminal/TradesTable";
import { useTrackedJob } from "../hooks/useTrackedJob";
import { useTerminalStore } from "../store/terminalStore";
import type {
  BacktestContext,
  BacktestDiagnostics,
  BacktestSummary,
  CapabilityCheckDTO,
  SymbolSpec,
} from "../types/terminal";
import { fmtINR, fmtNum, fmtPct, shiftIsoDate } from "../utils/format";

/** Column metadata for `comparison-*.csv` rows (strategy, years, score + Metrics fields). */
type ColKind = "text" | "int" | "num" | "pct" | "inr";
const COMPARE_COLS: Record<string, { label: string; kind: ColKind }> = {
  strategy: { label: "STRATEGY", kind: "text" },
  years: { label: "YEARS", kind: "num" },
  score: { label: "SCORE", kind: "num" },
  total_return_pct: { label: "RETURN %", kind: "pct" },
  cagr_pct: { label: "CAGR %", kind: "pct" },
  sharpe: { label: "SHARPE", kind: "num" },
  sortino: { label: "SORTINO", kind: "num" },
  calmar_ratio: { label: "CALMAR", kind: "num" },
  max_drawdown_pct: { label: "MAX DD %", kind: "pct" },
  max_drawdown_inr: { label: "MAX DD ₹", kind: "inr" },
  win_rate_pct: { label: "WIN RATE", kind: "pct" },
  profit_factor: { label: "PF", kind: "num" },
  expectancy_inr: { label: "EXPECT ₹", kind: "inr" },
  n_trades: { label: "TRADES", kind: "int" },
  avg_holding_days: { label: "AVG HOLD", kind: "num" },
  exposure_pct: { label: "EXPOSURE", kind: "pct" },
  annualized_vol_pct: { label: "ANN VOL", kind: "pct" },
  avg_win_inr: { label: "AVG WIN ₹", kind: "inr" },
  avg_loss_inr: { label: "AVG LOSS ₹", kind: "inr" },
  payoff_ratio: { label: "PAYOFF", kind: "num" },
  recovery_factor: { label: "RECOVERY", kind: "num" },
  max_consec_wins: { label: "MAX WIN STREAK", kind: "int" },
  max_consec_losses: { label: "MAX LOSS STREAK", kind: "int" },
  total_costs_inr: { label: "COSTS ₹", kind: "inr" },
  alpha_annual_pct: { label: "ALPHA %", kind: "pct" },
  beta: { label: "BETA", kind: "num" },
  max_drawdown_duration_days: { label: "DD DAYS", kind: "int" },
  turnover_inr: { label: "TURNOVER ₹", kind: "inr" },
  cost_drag_pct: { label: "COST DRAG", kind: "pct" },
  max_single_trade_profit_pct: { label: "BEST TRADE %", kind: "pct" },
  max_single_day_profit_pct: { label: "BEST DAY %", kind: "pct" },
  best_trade_inr: { label: "BEST TRADE ₹", kind: "inr" },
  worst_trade_inr: { label: "WORST TRADE ₹", kind: "inr" },
};

const TEARSHEET_METRICS: { key: keyof BacktestSummary; label: string; kind: ColKind }[] = [
  { key: "total_return_pct", label: "TOTAL RETURN", kind: "pct" },
  { key: "cagr_pct", label: "CAGR", kind: "pct" },
  { key: "sharpe", label: "SHARPE", kind: "num" },
  { key: "sortino", label: "SORTINO", kind: "num" },
  { key: "calmar_ratio", label: "CALMAR", kind: "num" },
  { key: "annualized_vol_pct", label: "ANN VOL", kind: "pct" },
  { key: "max_drawdown_pct", label: "MAX DD %", kind: "pct" },
  { key: "max_drawdown_inr", label: "MAX DD ₹", kind: "inr" },
  { key: "max_drawdown_duration_days", label: "MAX DD DAYS", kind: "int" },
  { key: "recovery_factor", label: "RECOVERY", kind: "num" },
  { key: "n_trades", label: "TRADES", kind: "int" },
  { key: "win_rate_pct", label: "WIN RATE", kind: "pct" },
  { key: "profit_factor", label: "PROFIT FACTOR", kind: "num" },
  { key: "expectancy_inr", label: "EXPECTANCY", kind: "inr" },
  { key: "payoff_ratio", label: "PAYOFF RATIO", kind: "num" },
  { key: "avg_win_inr", label: "AVG WIN", kind: "inr" },
  { key: "avg_loss_inr", label: "AVG LOSS", kind: "inr" },
  { key: "best_trade_inr", label: "BEST TRADE ₹", kind: "inr" },
  { key: "worst_trade_inr", label: "WORST TRADE ₹", kind: "inr" },
  { key: "max_single_trade_profit_pct", label: "BEST TRADE SHARE", kind: "pct" },
  { key: "max_single_day_profit_pct", label: "BEST DAY SHARE", kind: "pct" },
  { key: "max_consec_wins", label: "MAX WIN STREAK", kind: "int" },
  { key: "max_consec_losses", label: "MAX LOSS STREAK", kind: "int" },
  { key: "avg_holding_days", label: "AVG HOLD (D)", kind: "num" },
  { key: "exposure_pct", label: "EXPOSURE", kind: "pct" },
  { key: "turnover_inr", label: "TURNOVER", kind: "inr" },
  { key: "total_costs_inr", label: "TOTAL COSTS", kind: "inr" },
  { key: "cost_drag_pct", label: "COST DRAG", kind: "pct" },
  { key: "alpha_annual_pct", label: "ALPHA %", kind: "pct" },
  { key: "beta", label: "BETA", kind: "num" },
];

function fmtCompareCell(v: unknown, kind: ColKind): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  if (!Number.isFinite(n)) return String(v);
  switch (kind) {
    case "int":
      return fmtNum(n, 0);
    case "pct":
      return fmtPct(n, 2);
    case "inr":
      return fmtINR(n, 0);
    default:
      return fmtNum(n, 2);
  }
}

/** Typed, sortable, right-aligned comparison table (GET /api/comparison). */
function CompareTable({ rows }: { rows: Record<string, unknown>[] }) {
  const [sortKey, setSortKey] = useState<string | null>(null);
  const [sortDir, setSortDir] = useState<1 | -1>(-1);

  // Only render columns actually present in the data (never invent fields).
  const cols = rows.length
    ? Object.keys(rows[0])
        .filter((k) => k in COMPARE_COLS)
        .sort((a, b) => Object.keys(COMPARE_COLS).indexOf(a) - Object.keys(COMPARE_COLS).indexOf(b))
    : [];
  const extras = rows.length ? Object.keys(rows[0]).filter((k) => !(k in COMPARE_COLS)) : [];

  const sorted = rows.slice().sort((a, b) => {
    if (!sortKey) return 0;
    const av = a[sortKey];
    const bv = b[sortKey];
    if (typeof av === "number" && typeof bv === "number") return (av - bv) * sortDir;
    return String(av ?? "").localeCompare(String(bv ?? "")) * sortDir;
  });

  const toggleSort = (k: string) => {
    if (sortKey === k) setSortDir((d) => (d === 1 ? -1 : 1));
    else {
      setSortKey(k);
      setSortDir(-1);
    }
  };

  return (
    <div className="panel">
      <div className="panel-head">
        <span>LATEST STRATEGY COMPARISON</span>
        <span className="muted">{rows.length} ROWS · {cols.length + extras.length} COLS</span>
      </div>
      <div className="table-wrap">
        <table className="term-table">
          <thead>
            <tr>
              {cols.length === 0 && extras.length === 0 ? (
                <th>NO COMPARISON DATA</th>
              ) : (
                [...cols, ...extras].map((k) => {
                  const meta = COMPARE_COLS[k];
                  const align = meta && meta.kind !== "text" ? "r" : undefined;
                  return (
                    <th
                      key={k}
                      className={align}
                      style={{ cursor: "pointer" }}
                      onClick={() => toggleSort(k)}
                      title="Click to sort"
                    >
                      {meta?.label ?? k.replace(/_/g, " ").toUpperCase()}
                      {sortKey === k ? (sortDir === 1 ? " ▲" : " ▼") : ""}
                    </th>
                  );
                })
              )}
            </tr>
          </thead>
          <tbody>
            {sorted.map((row, i) => (
              <tr key={i}>
                {[...cols, ...extras].map((k) => {
                  const meta = COMPARE_COLS[k];
                  const align = meta && meta.kind !== "text" ? "r" : undefined;
                  return (
                    <td key={k} className={align}>
                      {meta ? fmtCompareCell(row[k], meta.kind) : String(row[k] ?? "—")}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function BacktestLabView() {
  const {
    backtestNames,
    backtestSummaries,
    validations,
    comparison,
    strategySpecs,
    deployments,
    refreshBacktests,
    setWorkspace,
    showToast,
  } = useTerminalStore();

  const [strategy, setStrategy] = useState("s2-vwap");
  const [timeframe, setTimeframe] = useState("5m");
  const [capital, setCapital] = useState("1000000");
  const [slippageBps, setSlippageBps] = useState("5");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [runName, setRunName] = useState("");
  const [useDemo, setUseDemo] = useState(false);
  const [ctx, setCtx] = useState<BacktestContext | null>(null);

  const [selectedRun, setSelectedRun] = useState<string>("");
  const [equity, setEquity] = useState<{ timestamp: string; equity: number }[]>([]);
  const [trades, setTrades] = useState<Record<string, unknown>[]>([]);
  const [orders, setOrders] = useState<Record<string, unknown>[]>([]);
  const [fills, setFills] = useState<Record<string, unknown>[]>([]);
  const [diagnostics, setDiagnostics] = useState<BacktestDiagnostics | null>(null);
  const [subTab, setSubTab] = useState<"tearsheet" | "compare" | "validation">("tearsheet");
  const [blotterTab, setBlotterTab] = useState<"trades" | "orders" | "fills">("trades");
  const [rejectedOnly, setRejectedOnly] = useState(false);
  const [showTradeMarkers, setShowTradeMarkers] = useState(true);
  const [showParams, setShowParams] = useState(false);
  const [paramDrafts, setParamDrafts] = useState<Record<string, string>>({});
  const [maxLossPerDay, setMaxLossPerDay] = useState("");
  const [capability, setCapability] = useState<CapabilityCheckDTO | null>(null);
  const [capabilityErr, setCapabilityErr] = useState<string | null>(null);
  const [dbRuns, setDbRuns] = useState<Record<string, unknown>[]>([]);
  const [selectedSymbols, setSelectedSymbols] = useState<SymbolSpec[]>([]);

  const activeDeploymentCfg = deployments.find((d) => d.strategy === strategy)?.config;
  const defaultSymbols = activeDeploymentCfg?.symbols || [];
  const defaultSymbolsSig = defaultSymbols.map((s) => `${s.symbol}:${s.segment}:${s.instrument}`).join(",");
  const selectedSymbolsSig = selectedSymbols.map((s) => `${s.symbol}:${s.segment}:${s.instrument}`).join(",");

  const buildDefaultParamDrafts = useCallback(() => {
    const specParams = strategySpecs[strategy]?.params || [];
    const cfgParams = (activeDeploymentCfg?.params || {}) as Record<string, unknown>;
    const out: Record<string, string> = {};
    for (const p of specParams) {
      const val = cfgParams[p.name] !== undefined ? cfgParams[p.name] : p.default;
      out[p.name] = val === undefined || val === null ? "" : String(val);
    }
    return out;
  }, [strategy, strategySpecs, activeDeploymentCfg]);

  useEffect(() => {
    setSelectedSymbols(defaultSymbols);
    setCapability(null);
    setCapabilityErr(null);
  }, [strategy, defaultSymbolsSig]);

  useEffect(() => {
    setParamDrafts(buildDefaultParamDrafts());
    const cfg = activeDeploymentCfg as Record<string, unknown> | undefined;
    const cfgMaxLoss = cfg?.max_loss_per_day_inr;
    setMaxLossPerDay(cfgMaxLoss != null ? String(cfgMaxLoss) : "");
    if (cfg?.capital != null) setCapital(String(cfg.capital));
    if (cfg?.slippage_bps != null) setSlippageBps(String(cfg.slippage_bps));
  }, [strategy, buildDefaultParamDrafts, activeDeploymentCfg]);

  // GET /api/backtests/runs — the backtest_runs registry (repro hashes + gate verdicts).
  // Note: only CLI `algod backtest` writes this table; API jobs write CSV artifacts only.
  const loadDbRuns = useCallback(async () => {
    try {
      setDbRuns(await api.backtestRuns(undefined, 50));
    } catch {
      setDbRuns([]);
    }
  }, []);

  useEffect(() => {
    void loadDbRuns();
  }, [loadDbRuns]);

  // POST /api/strategies/capability — pre-flight eligibility per symbol (run-local symbols).
  const runCapabilityCheck = async () => {
    setCapability(null);
    setCapabilityErr(null);
    const instruments = selectedSymbols.length > 0 ? selectedSymbols : defaultSymbols;
    if (instruments.length === 0) {
      setCapabilityErr("No instruments selected for this strategy.");
      return;
    }
    try {
      const res = await api.checkCapability({
        strategy,
        instruments: instruments.map((s) => ({
          symbol: s.symbol,
          segment: s.segment,
          security_id: s.security_id ?? s.symbol,
          instrument_type: s.instrument,
          lot_size: s.lot_size ?? 1,
          margin_pct: s.margin_pct ?? 1.0,
        })),
        timeframe,
        ...(fromDate ? { date_from: fromDate } : {}),
        ...(toDate ? { date_to: toDate } : {}),
      });
      setCapability(res);
    } catch (err) {
      setCapabilityErr(formatError(err));
    }
  };

  const contextReqIdRef = useRef(0);

  const loadContext = useCallback(async (strat: string, tf: string, syms?: string[]) => {
    const reqId = ++contextReqIdRef.current;
    try {
      const next = await api.backtestContext(strat, tf, undefined, syms);
      if (reqId !== contextReqIdRef.current) return;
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
      if (reqId !== contextReqIdRef.current) return;
      setCtx(null);
    }
  }, []);

  useEffect(() => {
    refreshBacktests();
  }, []);

  useEffect(() => {
    const names = selectedSymbols.map((s) => s.symbol).filter(Boolean);
    void loadContext(strategy, timeframe, names.length > 0 ? names : undefined);
  }, [strategy, timeframe, selectedSymbolsSig, loadContext]);

  useEffect(() => {
    if (!selectedRun && backtestNames.length) {
      setSelectedRun(backtestNames[backtestNames.length - 1]);
    }
  }, [backtestNames, selectedRun]);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    Promise.allSettled([
      api.backtestEquity(selectedRun),
      api.backtestTrades(selectedRun),
      api.backtestOrders(selectedRun),
      api.backtestFills(selectedRun),
      api.backtestDiagnostics(selectedRun),
    ]).then(([eq, tr, ord, fl, diag]) => {
      if (cancelled) return;
      setEquity(eq.status === "fulfilled" ? eq.value : []);
      setTrades(tr.status === "fulfilled" ? tr.value : []);
      setOrders(ord.status === "fulfilled" ? ord.value : []);
      setFills(fl.status === "fulfilled" ? fl.value : []);
      setDiagnostics(diag.status === "fulfilled" ? diag.value : null);
    });
    return () => {
      cancelled = true;
    };
  }, [selectedRun]);

  const { activeJob, trackedJob, submitJob } = useTrackedJob({
    onCompleted: async (job) => {
      if (job.kind === "strategy_fetch" || job.kind === "data_fetch" || job.kind === "demo_populate") {
        const names = selectedSymbols.map((s) => s.symbol).filter(Boolean);
        await loadContext(strategy, timeframe, names.length > 0 ? names : undefined);
        showToast("Market bars updated in BarStore", "ok");
      } else if (job.kind === "backtest") {
        await refreshBacktests();
        await loadDbRuns();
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
    if (ctx?.min_date && start < ctx.min_date) {
      setFromDate(ctx.min_date);
      setToDate(end);
      showToast(`Clamped to available ${timeframe} bars starting ${ctx.min_date}`, "info");
      return;
    }
    if (timeframe !== "daily" && monthsBack > 60 && !ctx?.has_data) {
      showToast("Dhan intraday minute API serves up to 5 years; daily supports 10Y+", "info");
    }
    setFromDate(start);
    setToDate(end);
  };

  const checkDateOrder = () => {
    if (fromDate && toDate && fromDate > toDate) {
      showToast("FROM date must be on or before TO date", "err");
      return false;
    }
    return true;
  };

  const parseParamOverrides = (): Record<string, unknown> => {
    const specParams = strategySpecs[strategy]?.params || [];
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

  const launchBacktest = () => {
    if (!checkDateOrder()) return;
    const paramOverrides = parseParamOverrides();
    const maxLossVal = maxLossPerDay.trim() !== "" ? Number(maxLossPerDay) : undefined;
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
          ...(selectedSymbols.length > 0 ? { symbols: selectedSymbols } : {}),
          ...(Object.keys(paramOverrides).length > 0 ? { params: paramOverrides } : {}),
          ...(maxLossVal !== undefined && Number.isFinite(maxLossVal) ? { max_loss_per_day_inr: maxLossVal } : {}),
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
          ...(selectedSymbols.length > 0 ? { symbols: selectedSymbols } : {}),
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
          ...(selectedSymbols.length > 0 ? { symbols: selectedSymbols } : {}),
        }),
      `Fetching ${timeframe} bars for ${strategy} ({id})...`,
    );

  return (
    <div className="view-backtest">
      {/* Runner Controls */}
      <div className="panel panel--form">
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
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              STRATEGY
              <select
                className="select"
                style={{ display: "block" }}
                value={strategy}
                onChange={(e) => {
                  const s = e.target.value;
                  setStrategy(s);
                  // Timeframe default comes from the strategy's spec timeframe (API), not a hardcoded rule.
                  const tf = strategySpecs[s]?.timeframe;
                  setTimeframe(tf === "daily" ? "daily" : "5m");
                }}
              >
                {(Object.keys(strategySpecs).length ? Object.keys(strategySpecs).sort() : ["s2-vwap"]).map(
                  (id) => (
                    <option key={id} value={id}>
                      {id}
                    </option>
                  )
                )}
              </select>
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              TIMEFRAME
              <select className="select" style={{ display: "block" }} value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
                <option value="5m">5m</option>
                <option value="1m">1m</option>
                <option value="daily">daily</option>
              </select>
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              CAPITAL
              <input className="input" style={{ display: "block", width: 95 }} value={capital} onChange={(e) => setCapital(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              SLIP (BPS)
              <input className="input" style={{ display: "block", width: 70 }} value={slippageBps} onChange={(e) => setSlippageBps(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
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
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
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
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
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
            <button className="btn" onClick={runCapabilityCheck}>
              <CheckCircle size={11} /> CHECK CAPABILITY
            </button>
            <button
              type="button"
              className={`btn ${showParams ? "btn-amber" : ""}`}
              onClick={() => setShowParams((v) => !v)}
            >
              <Sliders size={11} /> PARAMS &amp; RISK
            </button>
          </div>

          {showParams && (
            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 6, display: "flex", flexDirection: "column", gap: 6 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
                  EPHEMERAL STRATEGY PARAMS &amp; RISK OVERRIDES ({strategy})
                </span>
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={() => {
                    setParamDrafts(buildDefaultParamDrafts());
                    const cfgMaxLoss = (activeDeploymentCfg as Record<string, unknown> | undefined)?.max_loss_per_day_inr;
                    setMaxLossPerDay(cfgMaxLoss != null ? String(cfgMaxLoss) : "");
                  }}
                >
                  <RotateCcw size={10} /> RESET PARAMS
                </button>
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "flex-end" }}>
                <label className="mono" style={{ fontSize: "var(--fs-micro)" }} title="Daily loss limit in INR (empty = default 3% of capital)">
                  MAX DAILY LOSS ₹
                  <input
                    className="input"
                    placeholder="default"
                    style={{ display: "block", width: 110 }}
                    value={maxLossPerDay}
                    onChange={(e) => setMaxLossPerDay(e.target.value)}
                  />
                </label>
                {(strategySpecs[strategy]?.params || []).map((p) => (
                  <label
                    key={p.name}
                    className="mono"
                    style={{ fontSize: "var(--fs-micro)" }}
                    title={p.description || p.name}
                  >
                    {p.name.toUpperCase()}
                    {p.type_name === "bool" ? (
                      <select
                        className="select"
                        style={{ display: "block" }}
                        value={paramDrafts[p.name] ?? String(p.default)}
                        onChange={(e) => setParamDrafts((d) => ({ ...d, [p.name]: e.target.value }))}
                      >
                        <option value="true">true</option>
                        <option value="false">false</option>
                      </select>
                    ) : (
                      <input
                        className="input"
                        style={{ display: "block", width: 95 }}
                        value={paramDrafts[p.name] ?? ""}
                        onChange={(e) => setParamDrafts((d) => ({ ...d, [p.name]: e.target.value }))}
                      />
                    )}
                  </label>
                ))}
              </div>
            </div>
          )}

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: 6, display: "flex", flexDirection: "column", gap: 4 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
                RUN INSTRUMENTS (EPHEMERAL FOR THIS BACKTEST / FETCH)
              </span>
              {selectedSymbolsSig !== defaultSymbolsSig && (
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={() => setSelectedSymbols(defaultSymbols)}
                >
                  <RotateCcw size={10} /> RESET TO CONFIG
                </button>
              )}
            </div>
            <InstrumentSelector
              strategy={strategy}
              spec={strategySpecs[strategy]}
              value={selectedSymbols}
              onChange={setSelectedSymbols}
              onRefreshMaster={(seg) =>
                void submitJob(() => api.submitInstrumentsRefresh(seg), `Instrument master refresh (${seg}) queued: {id}`)
              }
            />
          </div>

          {/* POST /api/strategies/capability — per-symbol eligibility + reasons */}
          {(capability || capabilityErr) && (
            <div className="mono" style={{ fontSize: "var(--fs-micro)", borderTop: "1px solid var(--border)", paddingTop: 6 }}>
              {capabilityErr ? (
                <div className="neg">{capabilityErr}</div>
              ) : capability ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                  <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <span className={`badge ${capability.eligible ? "badge-pos" : "badge-neg"}`}>
                      {capability.eligible ? "ELIGIBLE" : "NOT ELIGIBLE"}
                    </span>
                    <span className="muted">
                      {capability.strategy_id} · {capability.timeframe}
                    </span>
                    {capability.reasons.map((r, i) => (
                      <span key={i} className="neg">· {r}</span>
                    ))}
                  </div>
                  <table className="term-table">
                    <thead>
                      <tr>
                        <th>SYMBOL</th>
                        <th>INSTRUMENT</th>
                        <th className="r">BARS</th>
                        <th>SUPPORTED</th>
                        <th>ELIGIBLE</th>
                        <th>REASONS</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(capability.per_symbol).map(([sym, info]) => (
                        <tr key={sym}>
                          <td className="amber">{sym}</td>
                          <td>{info.instrument_type}</td>
                          <td className="r">{info.bars ?? "—"}</td>
                          <td>
                            <span className={`badge ${info.supported ? "badge-pos" : "badge-neg"}`}>
                              {info.supported ? "YES" : "NO"}
                            </span>
                          </td>
                          <td>
                            <span className={`badge ${info.eligible ? "badge-pos" : "badge-neg"}`}>
                              {info.eligible ? "YES" : "NO"}
                            </span>
                          </td>
                          <td className="muted">{info.reasons.join("; ") || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
            </div>
          )}

          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
            <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>RANGE PRESETS:</span>
            <button className="btn btn-xs" onClick={() => applyPreset(null)} disabled={!ctx?.has_data}>ALL</button>
            <button className="btn btn-xs" onClick={() => applyPreset(1)}>1M</button>
            <button className="btn btn-xs" onClick={() => applyPreset(3)}>3M</button>
            <button className="btn btn-xs" onClick={() => applyPreset(12)}>1Y</button>
            <button className="btn btn-xs" onClick={() => applyPreset(60)}>5Y</button>
            <button
              className="btn btn-xs"
              onClick={() => applyPreset(120)}
              title={timeframe !== "daily" ? "10Y range (note: Dhan intraday API serves up to 5Y; daily supports 10Y+)" : "10 year range"}
            >
              10Y
            </button>
            <button className="btn btn-xs" onClick={() => { setFromDate(""); setToDate(""); }}>CLEAR</button>
            {ctx?.demo_available && (
              <label className="mono" style={{ fontSize: "var(--fs-micro)", display: "flex", alignItems: "center", gap: 4, marginLeft: 8, cursor: "pointer" }}>
                <input type="checkbox" checked={useDemo} onChange={(e) => setUseDemo(e.target.checked)} />
                <span>USE DEMO BARS</span>
                {useDemo && <span className="badge badge-cyan">DEMO</span>}
              </label>
            )}

            {ctx && (!ctx.has_data || ctx.missing_symbols.length > 0) && (
              <>
                <span className="mono neg" style={{ fontSize: "var(--fs-micro)", marginLeft: 8 }}>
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
                fontSize: "var(--fs-micro)",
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
        <div className="view-backtest-body">
          <div className="bt-picker" style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <span className="mono muted" style={{ fontSize: "var(--fs-chrome)" }}>SAVED RUN:</span>
            <select className="select" value={selectedRun} onChange={(e) => setSelectedRun(e.target.value)}>
              {backtestNames.length === 0 ? (
                <option value="">NO SAVED BACKTESTS</option>
              ) : (
                backtestNames.map((n) => (
                  <option key={n} value={n}>{n}</option>
                ))
              )}
            </select>
            <button className="btn btn-xs" onClick={() => { refreshBacktests(); void loadDbRuns(); }}>REFRESH LIST</button>
          </div>

          {/* GET /api/backtests/runs — run registry with repro hashes + gate verdicts */}
          <div className="bt-runs tile-col">
          <TablePanel
            title="BACKTEST RUN REGISTRY (backtest_runs)"
            headerRight={<span className="muted">{dbRuns.length} ROWS</span>}
            columns={[
              "RUN ID",
              "STRATEGY",
              "TF",
              "STATUS",
              "GATE",
              { label: "FROM", align: "r" },
              { label: "TO", align: "r" },
              "CODE HASH",
              "DATA HASH",
              { label: "", align: "r" },
            ]}
          >
            <tbody>
              {dbRuns.length === 0 ? (
                <tr>
                  <td colSpan={10} className="c muted">
                    NO DB RUNS YET — RUN A BACKTEST ABOVE TO RECORD IN SQLITE &amp; ARTIFACTS
                  </td>
                </tr>
              ) : (
                dbRuns.map((r, i) => {
                  const runId = String(r.run_id ?? "");
                  const hasArtifact = backtestNames.includes(runId);
                  return (
                    <tr key={i}>
                      <td className="amber">{runId}</td>
                      <td>{String(r.strategy ?? "")}</td>
                      <td>{String(r.timeframe ?? "")}</td>
                      <td>
                        <span className={`badge ${String(r.status) === "completed" ? "badge-pos" : "badge-muted"}`}>
                          {String(r.status ?? "—")}
                        </span>
                      </td>
                      <td>
                        {r.gate_passed == null ? (
                          <span className="muted">—</span>
                        ) : (
                          <span className={`badge ${r.gate_passed ? "badge-pos" : "badge-neg"}`}>
                            {r.gate_passed ? "PASS" : "FAIL"}
                          </span>
                        )}
                      </td>
                      <td className="r">{String(r.date_from ?? "—")}</td>
                      <td className="r">{String(r.date_to ?? "—")}</td>
                      <td className="muted">{String(r.code_git_hash ?? "—").slice(0, 8)}</td>
                      <td className="muted">{String(r.data_version_hash ?? "—").slice(0, 8)}</td>
                      <td className="r">
                        {hasArtifact ? (
                          <button className="btn btn-xs" onClick={() => setSelectedRun(runId)}>LOAD</button>
                        ) : (
                          <span className="muted">NO ARTIFACT</span>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </TablePanel>
          </div>

          <div className="kpi-strip bt-kpis">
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

          {/* Complete 30-metric Tearsheet */}
          {summary && (
            <div className="panel bt-metrics">
              <div className="panel-head">
                <span>TEARSHEET METRICS ({TEARSHEET_METRICS.length})</span>
                <span className="muted">{selectedRun}</span>
              </div>
              <div
                className="panel-body mono"
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fill, minmax(155px, 1fr))",
                  gap: "6px 12px",
                  fontSize: "var(--fs-micro)",
                }}
              >
                {TEARSHEET_METRICS.map((m) => {
                  const raw = summary[m.key];
                  const valStr =
                    m.key === "profit_factor" && (raw === Infinity || (raw == null && (summary.n_trades ?? 0) > 0))
                      ? "∞"
                      : fmtCompareCell(raw, m.kind);
                  return (
                    <div key={String(m.key)} style={{ display: "flex", justifyContent: "space-between", gap: 6, borderBottom: "1px solid var(--border)", paddingBottom: 2 }}>
                      <span className="muted">{m.label}</span>
                      <span>{valStr}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Diagnostics & Skipped / Rejected Signals */}
          {diagnostics && (
            <div className="panel bt-diag">
              <div className="panel-head">
                <span>DIAGNOSTICS &amp; SKIPPED / REJECTED SIGNALS</span>
                <span className="muted">
                  {diagnostics.available
                    ? `ORDERS ${diagnostics.orders_total} · FILLED ${diagnostics.orders_filled} · REJECTED ${diagnostics.orders_rejected} · EXPIRED ${diagnostics.orders_expired}`
                    : "LEGACY RUN (NO DIAGNOSTICS FILE)"}
                </span>
              </div>
              {diagnostics.available && (
                <div className="panel-body mono" style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "var(--fs-micro)" }}>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                    <span className="muted">SKIPPED SIGNALS:</span>
                    {Object.entries(diagnostics.skipped_trades || {}).map(([k, v]) => (
                      <span key={k} className={`badge ${v > 0 ? "badge-live" : "badge-muted"}`}>
                        {k}: {v}
                      </span>
                    ))}
                    <span className={`badge ${diagnostics.rejected_count > 0 ? "badge-neg" : "badge-pos"}`}>
                      risk_rejected: {diagnostics.rejected_count}
                    </span>
                    {diagnostics.final_cash !== undefined && (
                      <span className="muted">FINAL CASH {fmtINR(diagnostics.final_cash)}</span>
                    )}
                  </div>
                  {Object.keys(diagnostics.rejection_reasons || {}).length > 0 && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                      <span className="neg">REJECTION REASONS:</span>
                      {Object.entries(diagnostics.rejection_reasons).map(([reason, cnt]) => (
                        <span key={reason} className="badge badge-neg">
                          {reason} ({cnt})
                        </span>
                      ))}
                    </div>
                  )}
                  {(diagnostics.symbols?.length || Object.keys(diagnostics.params || {}).length > 0) && (
                    <div className="muted" style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
                      {diagnostics.symbols && diagnostics.symbols.length > 0 && (
                        <span>SYMBOLS: {diagnostics.symbols.join(", ")}</span>
                      )}
                      {diagnostics.risk_limits && diagnostics.risk_limits.max_loss_per_day_inr != null && (
                        <span>MAX DAILY LOSS: {fmtINR(Number(diagnostics.risk_limits.max_loss_per_day_inr))}</span>
                      )}
                      {diagnostics.params && Object.keys(diagnostics.params).length > 0 && (
                        <span>
                          PARAMS:{" "}
                          {Object.entries(diagnostics.params)
                            .map(([k, v]) => `${k}=${String(v)}`)
                            .join(" · ")}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          <div className="panel bt-chart">
            <div className="panel-head">
              <span>EQUITY CURVE + DRAWDOWN ({selectedRun || "—"})</span>
              <label className="mono muted" style={{ fontSize: "var(--fs-micro)", display: "flex", alignItems: "center", gap: 4, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={showTradeMarkers}
                  onChange={(e) => setShowTradeMarkers(e.target.checked)}
                />
                TRADE MARKERS ({trades.length})
              </label>
            </div>
            <div className="panel-body chart-fill" style={{ padding: 0 }}>
              <EquityDrawdownChart series={equity} trades={trades} showTradeMarkers={showTradeMarkers} />
            </div>
          </div>

          <div className="bt-trades tile-col">
            <div className="panel" style={{ display: "flex", flexDirection: "column", minHeight: 0, height: "100%" }}>
              <div className="panel-head" style={{ gap: 8, flexWrap: "wrap" }}>
                <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <button
                    type="button"
                    className={`btn btn-xs ${blotterTab === "trades" ? "btn-amber" : ""}`}
                    onClick={() => setBlotterTab("trades")}
                  >
                    TRADES ({trades.length})
                  </button>
                  <button
                    type="button"
                    className={`btn btn-xs ${blotterTab === "orders" ? "btn-amber" : ""}`}
                    onClick={() => setBlotterTab("orders")}
                  >
                    ORDERS &amp; REJECTIONS ({orders.length})
                  </button>
                  <button
                    type="button"
                    className={`btn btn-xs ${blotterTab === "fills" ? "btn-amber" : ""}`}
                    onClick={() => setBlotterTab("fills")}
                  >
                    FILLS &amp; FEES ({fills.length})
                  </button>
                </div>
                {blotterTab === "orders" && (
                  <label className="mono muted" style={{ fontSize: "var(--fs-micro)", display: "flex", alignItems: "center", gap: 4, cursor: "pointer" }}>
                    <input type="checkbox" checked={rejectedOnly} onChange={(e) => setRejectedOnly(e.target.checked)} />
                    REJECTED ONLY
                  </label>
                )}
              </div>
              <div className="table-wrap" style={{ flex: 1, minHeight: 0 }}>
                <table className="term-table">
                  {blotterTab === "trades" && (
                    <TradesTable trades={trades.slice().reverse()} detailed showReason />
                  )}
                  {blotterTab === "orders" && (
                    <>
                      <thead>
                        <tr>
                          <th>TS</th>
                          <th>SYMBOL</th>
                          <th>SIDE</th>
                          <th>TYPE</th>
                          <th className="r">QTY</th>
                          <th>STATUS</th>
                          <th>TAG</th>
                          <th>REASON</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(() => {
                          const shown = (rejectedOnly ? orders.filter((o) => String(o.status) === "rejected") : orders)
                            .slice(-250)
                            .reverse();
                          if (shown.length === 0) {
                            return (
                              <tr>
                                <td colSpan={8} className="c muted">
                                  {orders.length === 0 ? "NO ORDERS RECORDED FOR THIS RUN" : "NO MATCHING ORDERS"}
                                </td>
                              </tr>
                            );
                          }
                          return shown.map((o, idx) => {
                            const st = String(o.status || "");
                            const rawTs = String(o.ts || "");
                            const shortTs = rawTs.length >= 19 ? rawTs.slice(0, 19).replace("T", " ") : rawTs || "—";
                            return (
                              <tr key={idx}>
                                <td className="muted">{shortTs}</td>
                                <td className="amber">{String(o.symbol || "")}</td>
                                <td className={o.side === "BUY" ? "pos" : "neg"}>{String(o.side || "")}</td>
                                <td className="muted">{String(o.order_type || "")}</td>
                                <td className="r">{String(o.quantity ?? "")}</td>
                                <td>
                                  <span
                                    className={`badge ${
                                      st === "filled" ? "badge-pos" : st === "queued" ? "badge-cyan" : st === "rejected" ? "badge-neg" : "badge-muted"
                                    }`}
                                  >
                                    {st}
                                  </span>
                                </td>
                                <td className="muted">{String(o.tag || "—")}</td>
                                <td className={st === "rejected" ? "neg" : "muted"}>{String(o.reason || "—")}</td>
                              </tr>
                            );
                          });
                        })()}
                      </tbody>
                    </>
                  )}
                  {blotterTab === "fills" && (
                    <>
                      <thead>
                        <tr>
                          <th>TS</th>
                          <th>SYMBOL</th>
                          <th>SIDE</th>
                          <th className="r">QTY</th>
                          <th className="r">PRICE</th>
                          <th className="r">BROKERAGE</th>
                          <th className="r">STT</th>
                          <th className="r">TOTAL COST</th>
                          <th>TAG</th>
                        </tr>
                      </thead>
                      <tbody>
                        {fills.length === 0 ? (
                          <tr>
                            <td colSpan={9} className="c muted">NO FILLS RECORDED FOR THIS RUN</td>
                          </tr>
                        ) : (
                          fills
                            .slice(-250)
                            .reverse()
                            .map((f, idx) => {
                              const rawTs = String(f.ts || "");
                              const shortTs = rawTs.length >= 19 ? rawTs.slice(0, 19).replace("T", " ") : rawTs || "—";
                              return (
                                <tr key={idx}>
                                  <td className="muted">{shortTs}</td>
                                  <td className="amber">{String(f.symbol || "")}</td>
                                  <td className={f.side === "BUY" ? "pos" : "neg"}>{String(f.side || "")}</td>
                                  <td className="r">{String(f.quantity ?? "")}</td>
                                  <td className="r">{fmtNum(f.price != null ? Number(f.price) : null)}</td>
                                  <td className="r muted">{fmtINR(f.brokerage != null ? Number(f.brokerage) : null)}</td>
                                  <td className="r muted">{fmtINR(f.stt != null ? Number(f.stt) : null)}</td>
                                  <td className="r">{fmtINR(f.costs != null ? Number(f.costs) : null)}</td>
                                  <td className="muted">{String(f.tag || "—")}</td>
                                </tr>
                              );
                            })
                        )}
                      </tbody>
                    </>
                  )}
                </table>
              </div>
            </div>
          </div>
        </div>
      )}

      {subTab === "compare" && (
        <CompareTable rows={comparison} />
      )}

      {subTab === "validation" && (
        <div className="view-backtest-scroll">
          {validations.length === 0 ? (
            <div className="panel panel-body mono muted">No validation reports saved yet.</div>
          ) : (
            validations.map((v) => {
              const wf = (v.walk_forward || {}) as Record<string, unknown>;
              const regimes = (v.regimes || []) as Record<string, unknown>[];
              const stress = (v.cost_stress || []) as Record<string, unknown>[];
              const params = (v.param_sensitivity || []) as Record<string, unknown>[];
              const overall = v.overall || {};
              return (
                <div className="panel" key={v.name}>
                  <div className="panel-head">
                    <span>{v.name}</span>
                    <span className={`badge ${v.verdict === "PASS" ? "badge-pos" : v.verdict === "WARN" ? "badge-live" : "badge-neg"}`}>
                      {v.verdict}
                    </span>
                  </div>
                  <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    {/* Headline metrics from the report's `overall` block */}
                    <div className="kpi-strip">
                      <div className="kpi-box">
                        <div className="kpi-label">SELECTION SCORE</div>
                        <div className="kpi-val cyan">{fmtNum(v.selection_score)}</div>
                        <div className="kpi-sub">{v.n_trades ?? "—"} TRADES</div>
                      </div>
                      <div className="kpi-box">
                        <div className="kpi-label">OVERALL RETURN</div>
                        <div className={`kpi-val ${(overall.total_return_pct ?? 0) >= 0 ? "pos" : "neg"}`}>
                          {fmtPct(overall.total_return_pct)}
                        </div>
                        <div className="kpi-sub">CAGR {fmtPct(overall.cagr_pct)}</div>
                      </div>
                      <div className="kpi-box">
                        <div className="kpi-label">SHARPE / MAX DD</div>
                        <div className="kpi-val">{fmtNum(overall.sharpe)}</div>
                        <div className="kpi-sub neg">DD {fmtNum(overall.max_drawdown_pct)}%</div>
                      </div>
                      <div className="kpi-box">
                        <div className="kpi-label">WIN RATE / PF</div>
                        <div className="kpi-val">{fmtNum(overall.win_rate_pct, 1)}%</div>
                        <div className="kpi-sub">PF {fmtNum(overall.profit_factor)}</div>
                      </div>
                    </div>

                    {/* Walk-forward split (fields come straight from the report) */}
                    {Object.keys(wf).length > 0 && (
                      <div>
                        <div className="mono amber" style={{ fontSize: "var(--fs-micro)", marginBottom: 3 }}>WALK-FORWARD</div>
                        <table className="term-table">
                          <tbody>
                            {Object.entries(wf).map(([k, val]) => (
                              <tr key={k}>
                                <td className="muted">{k.replace(/_/g, " ")}</td>
                                <td className="r">
                                  {typeof val === "number" ? fmtNum(val) : val == null ? "—" : JSON.stringify(val)}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}

                    {/* Regime breakdown — dynamic columns, only fields the report contains */}
                    {regimes.length > 0 && (
                      <div>
                        <div className="mono amber" style={{ fontSize: "var(--fs-micro)", marginBottom: 3 }}>REGIME BREAKDOWN</div>
                        <div className="table-wrap">
                        <table className="term-table">
                          <thead>
                            <tr>
                              {Object.keys(regimes[0]).map((k) => (
                                <th key={k} className={typeof regimes[0][k] === "number" ? "r" : undefined}>{k.replace(/_/g, " ")}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {regimes.map((row, i) => (
                              <tr key={i}>
                                {Object.keys(regimes[0]).map((k) => (
                                  <td key={k} className={typeof row[k] === "number" ? "r" : undefined}>
                                    {typeof row[k] === "number" ? fmtNum(row[k] as number) : String(row[k] ?? "—")}
                                  </td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                        </div>
                      </div>
                    )}

                    {/* Cost stress / param sensitivity — only rendered when the report has them */}
                    {(stress.length > 0 || params.length > 0) && (
                      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                        {stress.length > 0 && (
                          <div className="table-wrap">
                            <div className="mono amber" style={{ fontSize: "var(--fs-micro)", marginBottom: 3 }}>COST STRESS</div>
                            <table className="term-table">
                              <thead>
                                <tr>
                                  {Object.keys(stress[0]).map((k) => (
                                    <th key={k} className={typeof stress[0][k] === "number" ? "r" : undefined}>{k.replace(/_/g, " ")}</th>
                                  ))}
                                </tr>
                              </thead>
                              <tbody>
                                {stress.map((row, i) => (
                                  <tr key={i}>
                                    {Object.keys(stress[0]).map((k) => (
                                      <td key={k} className={typeof row[k] === "number" ? "r" : undefined}>
                                        {typeof row[k] === "number" ? fmtNum(row[k] as number) : String(row[k] ?? "—")}
                                      </td>
                                    ))}
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                        {params.length > 0 && (
                          <div className="table-wrap">
                            <div className="mono amber" style={{ fontSize: "var(--fs-micro)", marginBottom: 3 }}>PARAMETER SENSITIVITY</div>
                            <table className="term-table">
                              <thead>
                                <tr>
                                  {Object.keys(params[0]).map((k) => (
                                    <th key={k} className={typeof params[0][k] === "number" ? "r" : undefined}>{k.replace(/_/g, " ")}</th>
                                  ))}
                                </tr>
                              </thead>
                              <tbody>
                                {params.map((row, i) => (
                                  <tr key={i}>
                                    {Object.keys(params[0]).map((k) => (
                                      <td key={k} className={typeof row[k] === "number" ? "r" : undefined}>
                                        {typeof row[k] === "number" ? fmtNum(row[k] as number) : String(row[k] ?? "—")}
                                      </td>
                                    ))}
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      )}
    </div>
  );
}
