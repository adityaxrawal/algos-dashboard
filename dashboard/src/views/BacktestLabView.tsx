import { holdoutMax } from "../utils/researchNotice";
import { usePreregBinding, useTrialPreview } from "../hooks/useResearchPreview";
import { ResearchNotice } from "./backtest/ResearchNotice";
import { resolveParams } from "../utils/cloneParams";
import { decSign, fmtDec } from "../utils/decimal";
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/client";
import {
  TIMEFRAMES,
  v1,
  type BacktestBody,
  type BacktestDetail,
  type BacktestRunRow,
  type SegmentStats,
} from "../api/v1";
import { JobsPanel } from "../components/terminal/JobsPanel";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import { EquityChart } from "./backtest/EquityChart";
import { AnalyticsPanel } from "./backtest/AnalyticsPanel";
import { MonteCarloPanel } from "./backtest/MonteCarloPanel";
import { SchemaForm } from "./backtest/SchemaForm";
import { RISK_FIELDS } from "./riskFields";
import { FillModelFields } from "./FillModelFields";
import { SizingFields } from "./SizingFields";
import { FnoFields } from "./FnoFields";
import { UniverseFields } from "./UniverseFields";
import { DEFAULT_FNO, fnoError, fromServerFno, toFnoPayload, type FnoForm } from "./fno";
import { DEFAULT_UNIVERSE, fromServerUniverse, toUniversePayload, universeError, type UniverseForm } from "./universe";
import { DEFAULT_FILL, fillError, fromServerFill, toFillPayload, type FillForm } from "./fillModel";
import { DEFAULT_SIZING, fromServer, sizingError, toPayload, type SizingForm } from "./sizing";
import { HCell, HGrid } from "../components/ui";
import { Loading } from "../components/ui/States";

/**
 * Backtest Lab (F4) — DASHBOARD_SPEC §6. Offers only what the engine/API
 * supports today (BacktestRequest): strategy params come from STR-03.
 */


const fmt = (v: unknown): string => {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(4);
  return typeof v === "object" ? JSON.stringify(v) : String(v);
};
const pnlClass = (n: number) => (n > 0 ? "pos" : n < 0 ? "neg" : "");
const ACTIVE = new Set(["queued", "running"]);

function Segment({ title, s }: { title: string; s: SegmentStats }) {
  const sg = decSign(s.net_pnl) ?? 0;
  return (
    <div className="kpi-box">
      <div className="kpi-label">{title}</div>
      <div className={`kpi-val ${sg > 0 ? "pos" : sg < 0 ? "neg" : ""}`}>{fmtDec(s.net_pnl, { dp: 2 })}</div>
      <div className="kpi-sub">
        {s.trades} trades · win {s.win_rate === null ? "—" : `${(s.win_rate * 100).toFixed(1)}%`} · PF {fmt(s.profit_factor)}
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

const DEFAULT_TRADE_COLS = [
  "entry_ts", "exit_ts", "symbol", "side", "qty",
  "entry_price", "exit_price", "gross_pnl", "costs", "net_pnl", "exit_reason",
];

function Results({ runId }: { runId: string }) {
  const detailQ = useQuery({
    queryKey: ["v1", "bt", runId],
    queryFn: () => v1.backtest(runId),
    refetchInterval: (q) => (q.state.data?.status && ACTIVE.has(q.state.data.status) ? 1_000 : false),
  });
  const done = Boolean(detailQ.data && !detailQ.data.status);
  const qc = useQueryClient();
  useEffect(() => {
    if (done) void qc.invalidateQueries({ queryKey: ["v1", "backtests"] }); // finished run → show it in history now
  }, [done, qc]);
  const [tradeCursorStack, setTradeCursorStack] = useState<(string | undefined)[]>([undefined]);
  const [showAllCols, setShowAllCols] = useState(false);
  const curTradeCursor = tradeCursorStack[tradeCursorStack.length - 1];
  const metricsQ = useQuery({ queryKey: ["v1", "bt", runId, "m"], queryFn: () => v1.backtestMetrics(runId), enabled: done });
  const equityQ = useQuery({ queryKey: ["v1", "bt", runId, "e"], queryFn: () => v1.backtestEquity(runId), enabled: done });
  const tradesQ = useQuery({
    queryKey: ["v1", "bt", runId, "t", curTradeCursor ?? ""],
    queryFn: () => v1.backtestTrades(runId, { limit: 50, cursor: curTradeCursor }),
    enabled: done,
  });

  if (detailQ.isPending) return <Loading />;
  if (detailQ.isError) return <ErrorCard err={detailQ.error} onRetry={() => void detailQ.refetch()} />;
  const d = detailQ.data;
  if (d.status) {
    return (
      <div className="mono fs-chrome">
        RUN {runId}: <span className="amber">{d.status.toUpperCase()}</span>
        {d.error && <span className="neg"> — {d.error}</span>}
      </div>
    );
  }
  const trades = tradesQ.data?.items ?? [];
  const allKeys = trades.length ? Object.keys(trades[0]) : [];
  const defaultCols = DEFAULT_TRADE_COLS.filter((c) => allKeys.includes(c));
  const tradeCols = showAllCols ? allKeys : (defaultCols.length ? defaultCols : allKeys.slice(0, 9));
  const m = metricsQ.data;
  return (
    <div className="stack">
      <div className="mono muted fs-micro u-d-flex u-ai-center u-gap-8px u-fw-wrap">
        <span>
          {runId} · cfg {d.config_hash?.slice(0, 10)} · code {d.code_git_hash?.slice(0, 8)} · data {d.data_version_hash?.slice(0, 10)}
        </span>
        {(["trades", "equity", "metrics"] as const).map((w) => (
          <a key={w} href={v1.backtestExportUrl(runId, w)} className="u-mr-8px">CSV:{w}</a>
        ))}
        <button
          type="button"
          className="btn btn-xs btn-amber"
          data-testid="deploy-from-run"
          onClick={() => {
            useTerminalStore.getState().setDeployDraft({
              strategy_id: String(d.config.strategy ?? ""),
              params: (d.config.params as Record<string, unknown>) ?? {},
              source_run_id: runId,
              config_hash: d.config_hash ?? undefined,
            });
            useTerminalStore.getState().setWorkspace("F1_FLEET");
          }}
        >
          DEPLOY THIS CONFIG
        </button>
      </div>
      {(d.warnings ?? []).length > 0 && (
        <div data-testid="run-warnings" className="u-bl-3px-solid-f5a524 u-pl-8px">
          {(d.warnings ?? []).map((w, i) => <div key={i} className="mono fs-chrome">⚠ {w}</div>)}
        </div>
      )}
      <div className="kpi-strip">
        {Object.entries(d.metrics ?? {})
          .filter(([, v]) => typeof v === "number" || typeof v === "string")
          .map(([k, v]) => (
            <div className="kpi-box" key={k}>
              <div className="kpi-label">{k.replace(/_/g, " ").toUpperCase()}</div>
              <div className="kpi-val">{fmt(v)}</div>
            </div>
          ))}
      </div>
      {m && (m.rejected_count ?? 0) > 0 && (
        <div className="mono amber fs-chrome">
          {m.rejected_count} orders rejected · {JSON.stringify(m.skipped_trades)}
        </div>
      )}
      {equityQ.data && <EquityChart points={equityQ.data.items} />}
      {m?.breakdowns.in_vs_out_of_sample && (
        <div>
          <div className="muted mono fs-micro">
            IN-SAMPLE vs OUT-OF-SAMPLE — split {m.breakdowns.in_vs_out_of_sample.split_date} ({m.breakdowns.in_vs_out_of_sample.rule})
          </div>
          <div className="kpi-strip">
            <Segment title="IN-SAMPLE" s={m.breakdowns.in_vs_out_of_sample.in_sample} />
            <Segment title="OUT-OF-SAMPLE" s={m.breakdowns.in_vs_out_of_sample.out_of_sample} />
          </div>
        </div>
      )}
      {m && (
        <div className="grid-2">
          <Bars title="BY YEAR" data={m.breakdowns.by_year} />
          <Bars title="BY DAY OF WEEK" data={m.breakdowns.by_day_of_week} />
          <Bars title="BY MONTH" data={m.breakdowns.by_month} />
        </div>
      )}
      <AnalyticsPanel runId={runId} />
      <MonteCarloPanel runId={runId} />
      {trades.length === 0 && tradesQ.data && <div className="mono muted">NO TRADES.</div>}
      {trades.length > 0 && (
        <div className="stack">
          <div className="u-d-flex u-ai-center u-jc-space-between u-gap-8px">
            <button type="button" className="btn btn-xs" onClick={() => setShowAllCols((v) => !v)}>
              {showAllCols ? "DEFAULT COLUMNS" : `ALL COLUMNS (${allKeys.length})`}
            </button>
            <div className="u-d-flex u-gap-6px">
              <button
                type="button"
                className="btn btn-xs"
                disabled={tradeCursorStack.length <= 1}
                onClick={() => setTradeCursorStack((s) => s.slice(0, -1))}
              >
                PREV
              </button>
              <button
                type="button"
                className="btn btn-xs"
                disabled={!tradesQ.data?.has_more || !tradesQ.data?.next_cursor}
                onClick={() => {
                  const nxt = tradesQ.data?.next_cursor;
                  if (nxt) setTradeCursorStack((s) => [...s, nxt]);
                }}
              >
                NEXT
              </button>
            </div>
          </div>
          <div className="u-ov-auto u-maxh-280px">
            <table className="term-table">
              <thead><tr>{tradeCols.map((c) => <th key={c}>{c.toUpperCase()}</th>)}</tr></thead>
              <tbody>
                {trades.map((t, i) => (
                  <tr key={i}>{tradeCols.map((c) => <td key={c} className="mono">{fmt(t[c])}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

function ComparePanel({ ids }: { ids: string[] }) {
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
            <tr key={k}><td className="mono">{k}</td>{q.data.items.map((i) => <td key={i.run_id} className="mono r">{fmt((i.metrics ?? {})[k])}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function BacktestLabView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();

  const strategiesQ = useQuery({ queryKey: ["v1", "strategies"], queryFn: v1.strategies });
  const [strategyId, setStrategyId] = useState(() => new URLSearchParams(window.location.search).get("strategy") ?? "");
  const [symbols, setSymbols] = useState("");
  const [timeframe, setTimeframe] = useState<string>("daily");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [capital, setCapital] = useState("1000000");
  const [slippage, setSlippage] = useState("5");
  const [oosSplit, setOosSplit] = useState("");
  const [benchmark, setBenchmark] = useState("");
  const [overnight, setOvernight] = useState(false);
  const [squareoff, setSquareoff] = useState(false);
  const [risk, setRisk] = useState<Record<string, string>>({});
  const [sizing, setSizing] = useState<SizingForm>(DEFAULT_SIZING);
  const [fill, setFill] = useState<FillForm>(DEFAULT_FILL);
  const [universe, setUniverse] = useState<UniverseForm>(DEFAULT_UNIVERSE);
  const [symbolMode, setSymbolMode] = useState<"typed" | "universe">("typed");
  const [histFilter, setHistFilter] = useState<{ strategy: string; status: string; from: string; to: string }>({ strategy: "", status: "", from: "", to: "" });
  const [histExtra, setHistExtra] = useState<BacktestRunRow[]>([]);
  const [histCursor, setHistCursor] = useState<string | null>(null);
  const [adjustVolume, setAdjustVolume] = useState(true);
  const [fno, setFno] = useState<FnoForm>(DEFAULT_FNO);
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [compare, setCompare] = useState<string[]>([]);

  const strategies = useMemo(() => strategiesQ.data?.items ?? [], [strategiesQ.data?.items]);
  useEffect(() => {
    if (!strategyId && strategies.length) setStrategyId(strategies[0].strategy_id);
  }, [strategies, strategyId]);

  const schemaQ = useQuery({
    queryKey: ["v1", "strategy-schema", strategyId],
    queryFn: () => v1.strategySchema(strategyId),
    enabled: Boolean(strategyId),
  });
  const presetsQ = useQuery({ queryKey: ["v1", "presets", strategyId], queryFn: () => v1.presets(strategyId), enabled: Boolean(strategyId) });
  const settingsQ = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });
  useEffect(() => {
    if (settingsQ.data) {
      setCapital(settingsQ.data.defaults.default_capital); // SET-02 defaults pre-fill new runs
      setSlippage(String(settingsQ.data.defaults.default_slippage_bps));
    }
  }, [settingsQ.data]);
  // Cloned parameters wait here for their strategy's schema (BUG-7): no timer, so a slow schema cannot overwrite them.
  const pendingParams = useRef<{ strategyId: string; params: Record<string, unknown> } | null>(null);
  const presetsRef = useRef(presetsQ.data);
  const presetApplied = useRef(false);
  useEffect(() => {
    presetsRef.current = presetsQ.data;
  }, [presetsQ.data]);
  const wantedPreset = () => new URLSearchParams(window.location.search).get("preset"); // F2 "USE IN BACKTEST"
  // Schema (re)loaded: defaults, or the cloned run's parameters if one is waiting for this strategy.
  useEffect(() => {
    if (!schemaQ.data) return;
    const pending = pendingParams.current?.strategyId === strategyId ? pendingParams.current.params : null;
    pendingParams.current = null;
    const wanted = wantedPreset();
    const preset = wanted ? presetsRef.current?.items.find((p) => p.preset_id === wanted) : undefined;
    presetApplied.current = Boolean(preset) || pending !== null;
    setParams(resolveParams(schemaQ.data.defaults, preset?.params, pending));
  }, [schemaQ.data, strategyId]);
  // Presets arriving after the schema must not reset the form: they only add the ?preset= values, once.
  useEffect(() => {
    const wanted = wantedPreset();
    const preset = wanted ? presetsQ.data?.items.find((p) => p.preset_id === wanted) : undefined;
    if (!preset || presetApplied.current) return;
    presetApplied.current = true;
    setParams((cur) => ({ ...cur, ...preset.params }));
  }, [presetsQ.data]);

  const historyQ = useQuery({
    queryKey: ["v1", "backtests", histFilter],
    queryFn: () =>
      v1.backtests({
        strategy: histFilter.strategy || undefined,
        status: histFilter.status || undefined,
        from: histFilter.from || undefined,
        to: histFilter.to || undefined,
        limit: 20,
      }),
    refetchInterval: (q) => (q.state.data?.items.some((r) => ACTIVE.has(r.status)) ? 2_000 : 10_000),
  });
  useEffect(() => {
    setHistExtra([]);
    setHistCursor(historyQ.data?.has_more ? historyQ.data.next_cursor : null);
  }, [historyQ.data]);
  const historyItems = useMemo(() => [...(historyQ.data?.items ?? []), ...histExtra], [historyQ.data, histExtra]);

  const symbolList = useMemo(
    () => symbols.split(/[\s,]+/).map((s) => s.trim().toUpperCase()).filter(Boolean),
    [symbols],
  );

  const formError = useMemo(() => {
    if (!strategyId) return "Select a strategy";
    if (symbolList.length === 0 && !fno.enabled && !(symbolMode === "universe" && universe.name)) {
      return "Enter at least one symbol (or select all members of a universe / enable F&O)";
    }
    if (!from || !to) return "Choose a date range";
    if (from > to) return "'from' must be on/before 'to'";
    if (oosSplit && !(oosSplit > from && oosSplit <= to)) return "OOS split must be after 'from' and on/before 'to'";
    if (!(Number(capital) > 0)) return "Capital must be > 0";
    if (!(Number(slippage) >= 0 && Number(slippage) <= 1000)) return "Slippage must be 0–1000 bps";
    return sizingError(sizing) ?? fillError(fill) ?? universeError(universe) ?? fnoError(fno, timeframe);
  }, [strategyId, symbolList, symbolMode, from, to, oosSplit, capital, slippage, sizing, fill, universe, fno, timeframe]);

  const buildBody = (): BacktestBody => {
      const riskNum: Record<string, number> = {};
      for (const [k, v] of Object.entries(risk)) if (v !== "") riskNum[k] = Number(v);
      const body: BacktestBody = {
        strategy_id: strategyId,
        symbols: symbolMode === "universe" && universe.name ? [] : symbolList.map((symbol) => ({ symbol })),
        timeframe,
        from,
        to,
        initial_capital: capital,
        slippage_bps: Number(slippage),
        params,
        allow_overnight: overnight,
        force_intraday_squareoff: squareoff,
        oos_split_date: oosSplit || null,
        benchmark: benchmark.trim().toUpperCase() || null,
        risk: riskNum,
        sizing: toPayload(sizing),
        fill_model: toFillPayload(fill),
        universe: toUniversePayload(universe),
        adjust_volume: adjustVolume,
        fno: toFnoPayload(fno),
      };
      return body;
  };
  const binding = usePreregBinding(strategyId);
  const trial = useTrialPreview("backtest", formError ? null : buildBody());
  const runM = useMutation({
    mutationFn: () => v1.runBacktest(buildBody()),
    onSuccess: (r) => {
      showToast(`Queued ${r.run_id} (position ${r.queue_position})${r.holdout_read ? " — read the hold-out window" : ""}`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "research"] });
      setSelected(r.run_id);
      void qc.invalidateQueries({ queryKey: ["v1", "backtests"] });
      void qc.invalidateQueries({ queryKey: ["v1", "jobs"] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });

  const deleteM = useMutation({
    mutationFn: (id: string) => v1.deleteBacktest(id),
    onSuccess: (_r, id) => {
      showToast(`Deleted ${id}`, "ok");
      if (selected === id) setSelected(null);
      setCompare((c) => c.filter((x) => x !== id));
      void qc.invalidateQueries({ queryKey: ["v1", "backtests"] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });

  const loadIntoForm = async (row: BacktestRunRow) => {
    try {
      const d: BacktestDetail = await v1.backtest(row.run_id);
      const c = d.config;
      setStrategyId(String(c.strategy_id ?? ""));
      setSymbols((c.symbols ?? []).map((s) => s.symbol).join(", "));
      setTimeframe(String(c.timeframe ?? "daily"));
      setFrom(String(c.from ?? ""));
      setTo(String(c.to ?? ""));
      setCapital(String(c.initial_capital ?? "1000000"));
      setSlippage(String(c.slippage_bps ?? 5));
      setOosSplit(String(c.oos_split_date ?? ""));
      setBenchmark(String(c.benchmark ?? ""));
      setOvernight(Boolean(c.allow_overnight));
      setSquareoff(Boolean(c.force_intraday_squareoff));
      setRisk(Object.fromEntries(Object.entries(c.risk ?? {}).map(([k, v]) => [k, String(v)])));
      setSizing(fromServer(c.sizing));
      setFill(fromServerFill(c.fill_model));
      setUniverse(fromServerUniverse(c.universe));
      setAdjustVolume(c.adjust_volume ?? true);
      setFno(fromServerFno(c.fno));
      const cloned = c.params ?? {};
      const sid = String(c.strategy_id ?? "");
      if (schemaQ.data && sid === strategyId) {
        setParams(resolveParams(schemaQ.data.defaults, undefined, cloned)); // schema already loaded: apply now
        presetApplied.current = true;
      } else {
        pendingParams.current = { strategyId: sid, params: { ...cloned } }; // applied when that schema arrives
      }
      showToast(`Loaded ${row.run_id} into the form — change parameters and run`, "ok");
    } catch (e) {
      showToast(formatError(e), "err");
    }
  };

  const noStrategies = strategiesQ.isSuccess && strategies.length === 0;
  const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

  return (
    <HGrid>
      <HCell span={12}>
      <div className="panel">
        <div className="panel-head"><span>BACKTEST LAB — SETUP</span><span className="muted">F4</span></div>
        <div className="panel-body stack">
          {strategiesQ.isPending && <Loading />}
          {strategiesQ.isError && <ErrorCard err={strategiesQ.error} onRetry={() => void strategiesQ.refetch()} />}
          {noStrategies && (
            <div className="mono muted fs-chrome">
              NO STRATEGIES REGISTERED — strategies are plugins (docs/guides/strategy-plugins.md); the form is
              enabled as soon as one is registered. Past runs below remain viewable.
            </div>
          )}
          <fieldset disabled={noStrategies || strategiesQ.isPending} className="u-b-0 u-p-0 u-m-0">
            <div className="config-form-grid">
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("STRATEGY")}
                <select className="select" value={strategyId} onChange={(e) => setStrategyId(e.target.value)}>
                  {strategies.map((s) => <option key={s.strategy_id} value={s.strategy_id}>{s.name} v{s.version}</option>)}
                </select>
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("PRESET")}
                <select className="select" value="" onChange={(e) => { const pr = presetsQ.data?.items.find((x) => x.preset_id === e.target.value); if (pr) setParams({ ...(schemaQ.data?.defaults ?? {}), ...pr.params }); }}>
                  <option value="">— load a saved preset —</option>
                  {presetsQ.data?.items.map((x) => <option key={x.preset_id} value={x.preset_id}>{x.name}</option>)}
                </select>
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SYMBOLS (comma-separated; segment auto-resolved)")}
                <input
                  className="input"
                  value={symbols}
                  disabled={symbolMode === "universe" && Boolean(universe.name)}
                  placeholder={symbolMode === "universe" && universe.name ? `All members of ${universe.name}` : "RELIANCE, NIFTY, TCS"}
                  onChange={(e) => setSymbols(e.target.value)}
                />
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SYMBOL SOURCE")}
                <select className="select" value={symbolMode} onChange={(e) => setSymbolMode(e.target.value as "typed" | "universe")}>
                  <option value="typed">Typed symbols</option>
                  <option value="universe">All members of universe</option>
                </select>
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("TIMEFRAME")}
                <select className="select" value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
                  {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("FROM")}<input className="input" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("TO")}<input className="input" type="date" value={to} max={holdoutMax(binding.data)} title={holdoutMax(binding.data) ? `Locked from ${binding.data?.holdout_start} until ${binding.data?.prereg} passes §6.2` : undefined} onChange={(e) => setTo(e.target.value)} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("BENCHMARK SYMBOL (optional, bars must be ingested)")}<input className="input" data-testid="benchmark" placeholder="NIFTY" value={benchmark} onChange={(e) => setBenchmark(e.target.value)} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("OOS SPLIT DATE (optional)")}<input className="input" type="date" value={oosSplit} onChange={(e) => setOosSplit(e.target.value)} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("INITIAL CAPITAL ₹")}<input className="input" inputMode="decimal" value={capital} onChange={(e) => setCapital(e.target.value)} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SLIPPAGE (bps)")}<input className="input" inputMode="decimal" value={slippage} onChange={(e) => setSlippage(e.target.value)} /></label>
              <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
                <input type="checkbox" checked={overnight} onChange={(e) => setOvernight(e.target.checked)} />{lbl("ALLOW OVERNIGHT")}
              </label>
              <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
                <input type="checkbox" checked={squareoff} onChange={(e) => setSquareoff(e.target.checked)} />{lbl("FORCE INTRADAY SQUARE-OFF")}
              </label>
            </div>
            <div className="mt-3">
              {lbl("RISK LIMITS (blank = not enforced; every order is still routed through the risk gate)")}
              <div className="config-form-grid">
                {RISK_FIELDS.map((f) => (
                  <label key={f.key} className="u-d-flex u-fd-column u-gap-3px">{lbl(f.label)}
                    <input className="input" type="number" min={0} value={risk[f.key] ?? ""} onChange={(e) => setRisk({ ...risk, [f.key]: e.target.value })} />
                  </label>
                ))}
              </div>
            </div>
            <div className="mt-3">
              <SizingFields value={sizing} onChange={setSizing} />
            </div>
            <div className="mt-3">
              <FillModelFields value={fill} onChange={setFill} />
            </div>
            <div className="mt-3">
              <UniverseFields value={universe} onChange={setUniverse} adjustVolume={adjustVolume} onAdjustVolume={setAdjustVolume} />
            </div>
            <div className="mt-3">
              <FnoFields value={fno} onChange={setFno} />
            </div>
            <div className="mt-3">
              {lbl("STRATEGY PARAMETERS (from schema)")}
              {schemaQ.isError && <ErrorCard err={schemaQ.error} onRetry={() => void schemaQ.refetch()} />}
              {schemaQ.data && <SchemaForm properties={schemaQ.data.schema.properties ?? {}} value={params} onChange={setParams} />}
            </div>
            <div className="u-mt-10px u-d-flex u-gap-10px u-ai-center">
              <button className="btn btn-amber" disabled={Boolean(formError) || runM.isPending || trial.data?.locked === true} onClick={() => runM.mutate()}>
                {runM.isPending ? "QUEUEING…" : "RUN BACKTEST"}
              </button>
              {formError && <span className="mono muted fs-chrome">{formError}</span>}
            </div>
            <ResearchNotice preview={trial.data} />
          </fieldset>
        </div>
      </div>
      </HCell>
      <HCell span={4}>
      <div className="panel">
        <div className="panel-head"><span>QUEUE</span></div>
        <JobsPanel maxHeight={180} />
      </div>
      </HCell>
      <HCell span={8}>
      <div className="panel">
        <div className="panel-head">
          <span>RUN HISTORY</span>
          <span className="muted mono fs-micro">select 2–6 to compare</span>
        </div>
        <div className="panel-body stack u-ov-auto">
          <div className="u-d-flex u-gap-6px u-fw-wrap u-ai-center">
            <select
              className="select"
              value={histFilter.strategy}
              onChange={(e) => setHistFilter((f) => ({ ...f, strategy: e.target.value }))}
            >
              <option value="">All strategies</option>
              {strategies.map((s) => <option key={s.strategy_id} value={s.strategy_id}>{s.strategy_id}</option>)}
            </select>
            <select
              className="select"
              value={histFilter.status}
              onChange={(e) => setHistFilter((f) => ({ ...f, status: e.target.value }))}
            >
              <option value="">All statuses</option>
              <option value="completed">completed</option>
              <option value="running">running</option>
              <option value="failed">failed</option>
            </select>
            <input className="input" type="date" value={histFilter.from} onChange={(e) => setHistFilter((f) => ({ ...f, from: e.target.value }))} title="Created from" />
            <input className="input" type="date" value={histFilter.to} onChange={(e) => setHistFilter((f) => ({ ...f, to: e.target.value }))} title="Created to" />
          </div>
          {historyQ.isPending && <Loading />}
          {historyQ.isError && <ErrorCard err={historyQ.error} onRetry={() => void historyQ.refetch()} />}
          {historyQ.data && historyItems.length === 0 && (
            <div className="mono muted">No runs match the filters.</div>
          )}
          {historyItems.length > 0 && (
            <table className="term-table">
              <thead><tr><th /><th>RUN</th><th>STRATEGY</th><th>TF</th><th>RANGE</th><th>STATUS</th><th>RETURN</th><th /></tr></thead>
              <tbody>
                {historyItems.map((r) => (
                  <tr key={r.run_id} className={selected === r.run_id ? "active" : ""}>
                    <td>
                      <input
                        type="checkbox"
                        checked={compare.includes(r.run_id)}
                        onChange={(e) =>
                          setCompare((c) => (e.target.checked ? [...c, r.run_id].slice(-6) : c.filter((x) => x !== r.run_id)))
                        }
                      />
                    </td>
                    <td className="mono cyan">{r.run_id}</td>
                    <td className="mono">{r.strategy}</td>
                    <td className="mono">{r.timeframe}</td>
                    <td className="mono">{r.date_from}→{r.date_to}</td>
                    <td className="mono">{r.status}</td>
                    <td className="mono r">{fmt((r.metrics ?? {})["total_return_pct"] ?? (r.metrics ?? {})["total_return"])}</td>
                    <td className="u-ws-nowrap">
                      <button className="btn btn-xs" onClick={() => setSelected(r.run_id)}>OPEN</button>{" "}
                      <button className="btn btn-xs" disabled={noStrategies} onClick={() => void loadIntoForm(r)}>CLONE</button>{" "}
                      <button
                        className="btn btn-xs btn-neg"
                        disabled={deleteM.isPending}
                        onClick={() => {
                          if (window.confirm(`Delete ${r.run_id}? This removes its artifacts and cannot be undone.`)) deleteM.mutate(r.run_id);
                        }}
                      >DEL</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {histCursor && (
            <button
              type="button"
              className="btn btn-xs"
              onClick={async () => {
                const page = await v1.backtests({
                  strategy: histFilter.strategy || undefined,
                  status: histFilter.status || undefined,
                  from: histFilter.from || undefined,
                  to: histFilter.to || undefined,
                  limit: 20,
                  cursor: histCursor,
                });
                setHistExtra((prev) => [...prev, ...page.items]);
                setHistCursor(page.has_more ? page.next_cursor : null);
              }}
            >
              LOAD MORE RUNS
            </button>
          )}
          <ComparePanel ids={compare} />
        </div>
      </div>
      </HCell>
      <HCell span={12}>
      {selected && (
        <div className="panel">
          <div className="panel-head"><span>RESULTS</span></div>
          <div className="panel-body"><Results runId={selected} /></div>
        </div>
      )}
      </HCell>
    </HGrid>
  );
}
