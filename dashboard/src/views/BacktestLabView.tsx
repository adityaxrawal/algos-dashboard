import { useEffect, useMemo, useState } from "react";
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
import { SeriesField } from "./SeriesField";
import { parseSeriesNames, seriesError } from "./series";
import { UniverseFields } from "./UniverseFields";
import { DEFAULT_FNO, fnoError, fromServerFno, toFnoPayload, type FnoForm } from "./fno";
import { DEFAULT_UNIVERSE, fromServerUniverse, toUniversePayload, universeError, type UniverseForm } from "./universe";
import { DEFAULT_FILL, fillError, fromServerFill, toFillPayload, type FillForm } from "./fillModel";
import { DEFAULT_SIZING, fromServer, sizingError, toPayload, type SizingForm } from "./sizing";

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
  return (
    <div className="kpi-box">
      <div className="kpi-label">{title}</div>
      <div className={`kpi-val ${pnlClass(s.net_pnl)}`}>{s.net_pnl.toFixed(2)}</div>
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
      <div className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{title}</div>
      {entries.map(([k, v]) => (
        <div key={k} style={{ display: "flex", gap: 6, alignItems: "center" }} className="mono">
          <span style={{ width: 70 }}>{k}</span>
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
  const metricsQ = useQuery({ queryKey: ["v1", "bt", runId, "m"], queryFn: () => v1.backtestMetrics(runId), enabled: done });
  const equityQ = useQuery({ queryKey: ["v1", "bt", runId, "e"], queryFn: () => v1.backtestEquity(runId), enabled: done });
  const tradesQ = useQuery({ queryKey: ["v1", "bt", runId, "t"], queryFn: () => v1.backtestTrades(runId), enabled: done });

  if (detailQ.isPending) return <div className="mono muted">LOADING…</div>;
  if (detailQ.isError) return <ErrorCard err={detailQ.error} onRetry={() => void detailQ.refetch()} />;
  const d = detailQ.data;
  if (d.status) {
    return (
      <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>
        RUN {runId}: <span className="amber">{d.status.toUpperCase()}</span>
        {d.error && <span className="neg"> — {d.error}</span>}
      </div>
    );
  }
  const trades = tradesQ.data?.items ?? [];
  const tradeCols = trades.length ? Object.keys(trades[0]).slice(0, 9) : [];
  const m = metricsQ.data;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
        {runId} · cfg {d.config_hash?.slice(0, 10)} · code {d.code_git_hash?.slice(0, 8)} · data {d.data_version_hash?.slice(0, 10)}
        {" · "}
        {(["trades", "equity", "metrics"] as const).map((w) => (
          <a key={w} href={v1.backtestExportUrl(runId, w)} style={{ marginRight: 8 }}>CSV:{w}</a>
        ))}
      </div>
      {(d.warnings ?? []).length > 0 && (
        <div data-testid="run-warnings" style={{ borderLeft: "3px solid #f5a524", paddingLeft: 8 }}>
          {(d.warnings ?? []).map((w, i) => <div key={i} className="mono" style={{ fontSize: "var(--fs-chrome)" }}>⚠ {w}</div>)}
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
        <div className="mono amber" style={{ fontSize: "var(--fs-chrome)" }}>
          {m.rejected_count} orders rejected · {JSON.stringify(m.skipped_trades)}
        </div>
      )}
      {equityQ.data && <EquityChart points={equityQ.data.items} />}
      {m?.breakdowns.in_vs_out_of_sample && (
        <div>
          <div className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>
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
        <div style={{ overflow: "auto", maxHeight: 280 }}>
          <table className="term-table">
            <thead><tr>{tradeCols.map((c) => <th key={c}>{c.toUpperCase()}</th>)}</tr></thead>
            <tbody>
              {trades.map((t, i) => (
                <tr key={i}>{tradeCols.map((c) => <td key={c} className="mono">{fmt(t[c])}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function ComparePanel({ ids }: { ids: string[] }) {
  const q = useQuery({ queryKey: ["v1", "bt", "cmp", ids.join(",")], queryFn: () => v1.compareBacktests(ids), enabled: ids.length >= 2 });
  if (ids.length < 2) return null;
  if (q.isPending) return <div className="mono muted">LOADING…</div>;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const keys = Array.from(new Set(q.data.items.flatMap((i) => Object.keys(i.metrics ?? {})))).filter((k) =>
    q.data.items.some((i) => ["number", "string"].includes(typeof (i.metrics ?? {})[k])),
  );
  return (
    <div style={{ overflow: "auto" }}>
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
  const [adjustVolume, setAdjustVolume] = useState(true);
  const [fno, setFno] = useState<FnoForm>(DEFAULT_FNO);
  const [seriesText, setSeriesText] = useState("");
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [compare, setCompare] = useState<string[]>([]);

  const strategies = strategiesQ.data?.items ?? [];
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
  useEffect(() => {
    if (!schemaQ.data) return;
    const wanted = new URLSearchParams(window.location.search).get("preset"); // F2 "USE IN BACKTEST"
    const preset = wanted ? presetsQ.data?.items.find((p) => p.preset_id === wanted) : undefined;
    setParams({ ...schemaQ.data.defaults, ...(preset?.params ?? {}) });
  }, [schemaQ.data, presetsQ.data]);

  const historyQ = useQuery({
    queryKey: ["v1", "backtests"],
    queryFn: () => v1.backtests({ limit: 20 }),
    refetchInterval: (q) => (q.state.data?.items.some((r) => ACTIVE.has(r.status)) ? 2_000 : 10_000),
  });

  const symbolList = useMemo(
    () => symbols.split(/[\s,]+/).map((s) => s.trim().toUpperCase()).filter(Boolean),
    [symbols],
  );

  const formError = useMemo(() => {
    if (!strategyId) return "Select a strategy";
    if (symbolList.length === 0 && !fno.enabled) return "Enter at least one symbol (or enable F&O)";
    if (!from || !to) return "Choose a date range";
    if (from > to) return "'from' must be on/before 'to'";
    if (oosSplit && !(oosSplit > from && oosSplit <= to)) return "OOS split must be after 'from' and on/before 'to'";
    if (!(Number(capital) > 0)) return "Capital must be > 0";
    if (!(Number(slippage) >= 0 && Number(slippage) <= 1000)) return "Slippage must be 0–1000 bps";
    return sizingError(sizing) ?? fillError(fill) ?? universeError(universe) ?? fnoError(fno, timeframe) ?? seriesError(parseSeriesNames(seriesText));
  }, [strategyId, symbolList, from, to, oosSplit, capital, slippage, sizing, fill, universe, fno, timeframe, seriesText]);

  const runM = useMutation({
    mutationFn: () => {
      const riskNum: Record<string, number> = {};
      for (const [k, v] of Object.entries(risk)) if (v !== "") riskNum[k] = Number(v);
      const body: BacktestBody = {
        strategy_id: strategyId,
        symbols: symbolList.map((symbol) => ({ symbol, segment: "NSE_EQ", instrument: "EQUITY" })),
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
        series: parseSeriesNames(seriesText),
      };
      return v1.runBacktest(body);
    },
    onSuccess: (r) => {
      showToast(`Queued ${r.run_id} (position ${r.queue_position})`, "ok");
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
      setSeriesText((c.series ?? []).join(", "));
      // params last, after the schema effect for this strategy has had its chance to reset defaults
      setTimeout(() => setParams({ ...(c.params ?? {}) }), 400);
      showToast(`Loaded ${row.run_id} into the form — change parameters and run`, "ok");
    } catch (e) {
      showToast(formatError(e), "err");
    }
  };

  const noStrategies = strategiesQ.isSuccess && strategies.length === 0;
  const lbl = (t: string) => <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{t}</span>;
  const col = { display: "flex", flexDirection: "column", gap: 3 } as const;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="panel">
        <div className="panel-head"><span>BACKTEST LAB — SETUP</span><span className="muted">F4</span></div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {strategiesQ.isPending && <div className="mono muted">LOADING…</div>}
          {strategiesQ.isError && <ErrorCard err={strategiesQ.error} onRetry={() => void strategiesQ.refetch()} />}
          {noStrategies && (
            <div className="mono muted" style={{ fontSize: "var(--fs-chrome)" }}>
              NO STRATEGIES REGISTERED — strategies are plugins (docs/guides/strategy-plugins.md); the form is
              enabled as soon as one is registered. Past runs below remain viewable.
            </div>
          )}
          <fieldset disabled={noStrategies || strategiesQ.isPending} style={{ border: 0, padding: 0, margin: 0 }}>
            <div className="config-form-grid">
              <label style={col}>{lbl("STRATEGY")}
                <select className="select" value={strategyId} onChange={(e) => setStrategyId(e.target.value)}>
                  {strategies.map((s) => <option key={s.strategy_id} value={s.strategy_id}>{s.name} v{s.version}</option>)}
                </select>
              </label>
              <label style={col}>{lbl("PRESET")}
                <select className="select" value="" onChange={(e) => { const pr = presetsQ.data?.items.find((x) => x.preset_id === e.target.value); if (pr) setParams({ ...(schemaQ.data?.defaults ?? {}), ...pr.params }); }}>
                  <option value="">— load a saved preset —</option>
                  {presetsQ.data?.items.map((x) => <option key={x.preset_id} value={x.preset_id}>{x.name}</option>)}
                </select>
              </label>
              <label style={col}>{lbl("SYMBOLS (NSE EQUITY, comma-separated)")}
                <input className="input" value={symbols} placeholder="RELIANCE, TCS" onChange={(e) => setSymbols(e.target.value)} />
              </label>
              <label style={col}>{lbl("TIMEFRAME")}
                <select className="select" value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
                  {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
              </label>
              <label style={col}>{lbl("FROM")}<input className="input" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
              <label style={col}>{lbl("TO")}<input className="input" type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
              <label style={col}>{lbl("BENCHMARK SYMBOL (optional, bars must be ingested)")}<input className="input" data-testid="benchmark" placeholder="NIFTY" value={benchmark} onChange={(e) => setBenchmark(e.target.value)} /></label>
              <label style={col}>{lbl("OOS SPLIT DATE (optional)")}<input className="input" type="date" value={oosSplit} onChange={(e) => setOosSplit(e.target.value)} /></label>
              <label style={col}>{lbl("INITIAL CAPITAL ₹")}<input className="input" inputMode="decimal" value={capital} onChange={(e) => setCapital(e.target.value)} /></label>
              <label style={col}>{lbl("SLIPPAGE (bps)")}<input className="input" inputMode="decimal" value={slippage} onChange={(e) => setSlippage(e.target.value)} /></label>
              <label style={{ ...col, flexDirection: "row", alignItems: "center", gap: 6 }}>
                <input type="checkbox" checked={overnight} onChange={(e) => setOvernight(e.target.checked)} />{lbl("ALLOW OVERNIGHT")}
              </label>
              <label style={{ ...col, flexDirection: "row", alignItems: "center", gap: 6 }}>
                <input type="checkbox" checked={squareoff} onChange={(e) => setSquareoff(e.target.checked)} />{lbl("FORCE INTRADAY SQUARE-OFF")}
              </label>
            </div>
            <div style={{ marginTop: 10 }}>
              {lbl("RISK LIMITS (blank = not enforced; every order is still routed through the risk gate)")}
              <div className="config-form-grid">
                {RISK_FIELDS.map((f) => (
                  <label key={f.key} style={col}>{lbl(f.label)}
                    <input className="input" type="number" min={0} value={risk[f.key] ?? ""} onChange={(e) => setRisk({ ...risk, [f.key]: e.target.value })} />
                  </label>
                ))}
              </div>
            </div>
            <div style={{ marginTop: 10 }}>
              <SizingFields value={sizing} onChange={setSizing} />
            </div>
            <div style={{ marginTop: 10 }}>
              <FillModelFields value={fill} onChange={setFill} />
            </div>
            <div style={{ marginTop: 10 }}>
              <UniverseFields value={universe} onChange={setUniverse} adjustVolume={adjustVolume} onAdjustVolume={setAdjustVolume} />
            </div>
            <div style={{ marginTop: 10 }}>
              <FnoFields value={fno} onChange={setFno} />
            </div>
            <div style={{ marginTop: 10 }}>
              <SeriesField value={seriesText} onChange={setSeriesText} />
            </div>
            <div style={{ marginTop: 10 }}>
              {lbl("STRATEGY PARAMETERS (from schema)")}
              {schemaQ.isError && <ErrorCard err={schemaQ.error} onRetry={() => void schemaQ.refetch()} />}
              {schemaQ.data && <SchemaForm properties={schemaQ.data.schema.properties ?? {}} value={params} onChange={setParams} />}
            </div>
            <div style={{ marginTop: 10, display: "flex", gap: 10, alignItems: "center" }}>
              <button className="btn btn-amber" disabled={Boolean(formError) || runM.isPending} onClick={() => runM.mutate()}>
                {runM.isPending ? "QUEUEING…" : "RUN BACKTEST"}
              </button>
              {formError && <span className="mono muted" style={{ fontSize: "var(--fs-chrome)" }}>{formError}</span>}
            </div>
          </fieldset>
        </div>
      </div>

      <div className="panel">
        <div className="panel-head"><span>QUEUE</span></div>
        <JobsPanel maxHeight={180} />
      </div>

      <div className="panel">
        <div className="panel-head">
          <span>RUN HISTORY</span>
          <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>select 2–6 to compare</span>
        </div>
        <div className="panel-body" style={{ overflow: "auto" }}>
          {historyQ.isPending && <div className="mono muted">LOADING…</div>}
          {historyQ.isError && <ErrorCard err={historyQ.error} onRetry={() => void historyQ.refetch()} />}
          {historyQ.data && historyQ.data.items.length === 0 && (
            <div className="mono muted">No runs yet — configure your first backtest.</div>
          )}
          {historyQ.data && historyQ.data.items.length > 0 && (
            <table className="term-table">
              <thead><tr><th /><th>RUN</th><th>STRATEGY</th><th>TF</th><th>RANGE</th><th>STATUS</th><th>RETURN</th><th /></tr></thead>
              <tbody>
                {historyQ.data.items.map((r) => (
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
                    <td style={{ whiteSpace: "nowrap" }}>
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
          <ComparePanel ids={compare} />
        </div>
      </div>

      {selected && (
        <div className="panel">
          <div className="panel-head"><span>RESULTS</span></div>
          <div className="panel-body"><Results runId={selected} /></div>
        </div>
      )}
    </div>
  );
}
