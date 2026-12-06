import { PipelinePanel } from "./PipelinePanel";
import { holdoutMax } from "../../utils/researchNotice";
import { usePreregBinding, useTrialPreview } from "../../hooks/useResearchPreview";
import { ResearchNotice } from "../backtest/ResearchNotice";
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { TIMEFRAMES, v1, type BacktestBody, type ResearchBody, type ResearchResult } from "../../api/v1";
import { JobsPanel } from "../../components/terminal/JobsPanel";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";
import { EquityChart } from "../backtest/EquityChart";
import { SchemaForm } from "../backtest/SchemaForm";
import { FillModelFields } from "../FillModelFields";
import { SizingFields } from "../SizingFields";
import { FnoFields } from "../FnoFields";
import { UniverseFields } from "../UniverseFields";
import { DEFAULT_FNO, fnoError, toFnoPayload, type FnoForm } from "../fno";
import { DEFAULT_UNIVERSE, toUniversePayload, universeError, type UniverseForm } from "../universe";
import { DEFAULT_FILL, fillError, toFillPayload, type FillForm } from "../fillModel";
import { DEFAULT_SIZING, sizingError, toPayload, type SizingForm } from "../sizing";
import { defaultRanges, gridSize, rangesError, toRangesPayload, verdict, type RangeRows } from "./researchForm";
import { HCell, HGrid } from "../../components/ui";
import { Loading } from "../../components/ui/States";

const OBJECTIVES = [
  ["sharpe", "Sharpe"], ["sortino", "Sortino"], ["total_return", "Total return %"],
  ["calmar", "Calmar"], ["profit_factor", "Profit factor"], ["expectancy", "Expectancy ₹"],
] as const;

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;
const num = (v: unknown, d = 3): string =>
  typeof v === "number" && Number.isFinite(v) ? (Number.isInteger(v) ? String(v) : v.toFixed(d)) : "—";
const paramText = (p: Record<string, unknown> | null | undefined) =>
  p ? Object.entries(p).map(([k, v]) => `${k}=${String(v)}`).join(" ") : "—";
const LEVEL_COLOR = { good: "var(--pos, #3fb950)", warn: "var(--amber)", bad: "var(--neg, #e5484d)" } as const;

function Tile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="kpi-box">
      <div className="kpi-label">{label}</div>
      <div className="kpi-val">{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

function OptimizeResults({ r }: { r: ResearchResult }) {
  const [all, setAll] = useState(false);
  const trials = useMemo(
    () => [...(r.trials ?? [])].sort((a, b) => (b.objective ?? -Infinity) - (a.objective ?? -Infinity)),
    [r.trials],
  );
  const shown = all ? trials : trials.slice(0, 20);
  const ov = r.overfitting ?? null;
  const v = verdict(ov);
  return (
    <div className="stack" data-testid="optimize-results">
      <div className="mono" data-testid="verdict" style={{ borderLeft: `3px solid ${LEVEL_COLOR[v.level]}`, paddingLeft: 8 }}>
        <b style={{ color: LEVEL_COLOR[v.level] }}>{v.level === "good" ? "PASSES SCREEN" : v.level === "bad" ? "LIKELY OVERFIT" : "UNPROVEN"}</b>{" "}
        — {v.text}
      </div>
      <div className="grid-4">
        <Tile label={`BEST ${r.objective.toUpperCase()}`} value={num(r.best?.objective)} sub={paramText(r.best?.params)} />
        <Tile label="DEFLATED SHARPE" value={ov ? num(ov.deflated_sharpe, 2) : "—"} sub={ov ? `PSR vs 0: ${num(ov.psr_vs_zero, 2)}` : undefined} />
        <Tile label="PROB. OF OVERFITTING" value={ov?.pbo != null ? `${(ov.pbo * 100).toFixed(0)}%` : "—"} sub="CSCV, lower is better" />
        <Tile label="PLATEAU SCORE" value={ov?.plateau_score != null ? num(ov.plateau_score, 2) : "—"} sub="neighbours ÷ best, higher is better" />
        <Tile
          label="TRIALS"
          value={String(r.info?.n ?? trials.length)}
          sub={r.info ? `${r.info.method}${r.info.sampled ? ` sample of ${r.info.grid_size}` : ""} · seed ${r.info.seed}` : undefined}
        />
        {r.holdout && (
          <Tile
            label="HOLD-OUT (UNSEEN)"
            value={num(r.holdout.objective)}
            sub={`in-sample ${num(r.holdout.in_sample_objective)} · ${r.holdout.n_trades} trades · from ${r.holdout.start.slice(0, 10)}`}
          />
        )}
      </div>
      <div className="u-ov-auto u-maxh-340px">
        <table className="term-table">
          <thead><tr><th>#</th><th>PARAMS</th><th>{r.objective.toUpperCase()}</th><th>TRADES</th><th>RETURN %</th><th>MAX DD %</th><th>SHARPE</th></tr></thead>
          <tbody>
            {shown.map((t, i) => (
              <tr key={i} className={t === r.best || t.params === r.best?.params ? "active" : ""} title={t.error ?? undefined}>
                <td className="mono">{i + 1}</td>
                <td className="mono">{paramText(t.params)}{t.error ? " ⚠" : ""}</td>
                <td className="mono r">{num(t.objective)}</td>
                <td className="mono r">{t.n_trades}</td>
                <td className="mono r">{num(t.metrics.total_return_pct, 2)}</td>
                <td className="mono r">{num(t.metrics.max_drawdown_pct, 2)}</td>
                <td className="mono r">{num(t.metrics.sharpe, 2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {trials.length > 20 && <button className="btn btn-xs" onClick={() => setAll(!all)}>{all ? "SHOW TOP 20" : `SHOW ALL ${trials.length}`}</button>}
      {r.sensitivity && (
        <div className="grid-2">
          {Object.entries(r.sensitivity).map(([name, rows]) => (
            <div key={name}>
              {lbl(`SENSITIVITY — mean ${r.objective} by ${name}`)}
              <table className="term-table">
                <tbody>
                  {rows.map((x) => (
                    <tr key={String(x.value)}><td className="mono">{String(x.value)}</td><td className="mono r">{num(x.mean_objective)}</td><td className="mono muted r">n={x.n}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function WalkForwardResults({ r }: { r: ResearchResult }) {
  const s = r.summary;
  const points = (r.oos_equity ?? []).map(([ts, equity]) => ({ ts, equity }));
  return (
    <div className="stack" data-testid="wf-results">
      {s && (
        <div className="grid-4">
          <Tile label="OOS SHARPE" value={num(s.oos_sharpe, 2)} sub="stitched, excess of risk-free" />
          <Tile label="OOS RETURN %" value={num(s.oos_total_return_pct, 2)} />
          <Tile label="DEGRADATION" value={num(s.degradation_ratio, 2)} sub={`OOS ÷ IS ${r.objective} (1.0 = no decay)`} />
          <Tile label="PROFITABLE FOLDS" value={`${s.profitable_folds}/${s.n_folds}`} sub={`mean IS ${num(s.mean_is_objective, 2)} · OOS ${num(s.mean_oos_objective, 2)}`} />
        </div>
      )}
      {points.length > 1 && <div><div className="muted mono fs-micro">STITCHED OUT-OF-SAMPLE EQUITY</div><EquityChart points={points} /></div>}
      <table className="term-table">
        <thead><tr><th>FOLD</th><th>TRAIN</th><th>TEST</th><th>CHOSEN PARAMS</th><th>IS</th><th>OOS</th><th>OOS TRADES</th></tr></thead>
        <tbody>
          {(r.folds ?? []).map((f) => (
            <tr key={f.index}>
              <td className="mono">{f.index + 1}</td>
              <td className="mono">{f.train_start.slice(0, 10)}→{f.train_end.slice(0, 10)}</td>
              <td className="mono">{f.test_start.slice(0, 10)}→{f.test_end.slice(0, 10)}</td>
              <td className="mono">{paramText(f.best_params)}</td>
              <td className="mono r">{num(f.is_objective)}</td>
              <td className="mono r">{num(f.oos_objective)}</td>
              <td className="mono r">{f.oos_trades}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {r.param_stability && (
        <div>
          {lbl("PARAMETER STABILITY — a robust strategy picks similar values in every fold")}
          <table className="term-table">
            <thead><tr><th>PARAM</th><th>CHOSEN PER FOLD</th><th>DISTINCT</th><th>MOST COMMON</th></tr></thead>
            <tbody>
              {Object.entries(r.param_stability).map(([k, p]) => (
                <tr key={k}>
                  <td className="mono">{k}</td><td className="mono">{p.values.map(String).join(", ")}</td>
                  <td className="mono r">{p.distinct}</td>
                  <td className="mono">{String(p.mode)} ({p.mode_share != null ? `${(p.mode_share * 100).toFixed(0)}%` : "—"})</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Results({ runId }: { runId: string }) {
  // the artifact only exists once the job finishes (404 before that), so keep polling while it is missing
  const q = useQuery({
    queryKey: ["v1", "research", runId],
    queryFn: () => v1.research(runId),
    retry: false,
    refetchInterval: (query) => (query.state.status === "error" ? 2_000 : false),
  });
  if (q.isPending) return <Loading />;
  if (q.isError) return <div className="mono muted" data-testid="research-waiting">WAITING FOR THE RUN TO FINISH — see the queue above. ({formatError(q.error)})</div>;
  const r = q.data;
  return (
    <div>
      <div className="mono muted u-fs-micro u-mb-6px">
        {r.run_id} · {r.kind} · config {r.config_hash.slice(0, 10)} · code {r.code_git_hash.slice(0, 8)} · data {r.data_version_hash.slice(0, 10)}
      </div>
      {r.kind === "optimize" ? <OptimizeResults r={r} /> : <WalkForwardResults r={r} />}
    </div>
  );
}

export function ResearchView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const strategiesQ = useQuery({ queryKey: ["v1", "strategies"], queryFn: v1.strategies });
  const strategies = useMemo(() => strategiesQ.data?.items ?? [], [strategiesQ.data?.items]);
  const [strategyId, setStrategyId] = useState("");
  const [kind, setKind] = useState<"optimize" | "walk_forward">("optimize");
  const [symbols, setSymbols] = useState("");
  const [timeframe, setTimeframe] = useState<string>("daily");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [capital, setCapital] = useState("1000000");
  const [slippage, setSlippage] = useState("5");
  const [overnight, setOvernight] = useState(false);
  const [squareoff, setSquareoff] = useState(false);
  const [objective, setObjective] = useState("sharpe");
  const [method, setMethod] = useState<"grid" | "random">("grid");
  const [maxIter, setMaxIter] = useState("200");
  const [seed, setSeed] = useState("7");
  const [holdout, setHoldout] = useState("0");
  const [windows, setWindows] = useState("5");
  const [trainRatio, setTrainRatio] = useState("70");
  const [wfMode, setWfMode] = useState<"rolling" | "anchored">("rolling");
  const [purge, setPurge] = useState("0");
  const [sizing, setSizing] = useState<SizingForm>(DEFAULT_SIZING);
  const [fill, setFill] = useState<FillForm>(DEFAULT_FILL);
  const [universe, setUniverse] = useState<UniverseForm>(DEFAULT_UNIVERSE);
  const [adjustVolume, setAdjustVolume] = useState(true);
  const [fno, setFno] = useState<FnoForm>(DEFAULT_FNO);
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [ranges, setRanges] = useState<RangeRows>({});
  const [selected, setSelected] = useState<string | null>(null);

  useEffect(() => { if (!strategyId && strategies.length) setStrategyId(strategies[0].strategy_id); }, [strategies, strategyId]);
  const schemaQ = useQuery({
    queryKey: ["v1", "strategy-schema", strategyId],
    queryFn: () => v1.strategySchema(strategyId),
    enabled: Boolean(strategyId),
  });
  const props = useMemo(() => schemaQ.data?.schema.properties ?? {}, [schemaQ.data?.schema.properties]);
  useEffect(() => {
    if (schemaQ.data) {
      setParams({ ...schemaQ.data.defaults });
      setRanges(defaultRanges(schemaQ.data.schema.properties ?? {}));
    }
  }, [schemaQ.data]);

  const historyQ = useQuery({ queryKey: ["v1", "research"], queryFn: v1.researchList, refetchInterval: 4_000 });
  const symbolList = useMemo(() => symbols.split(/[\s,]+/).map((s) => s.trim().toUpperCase()).filter(Boolean), [symbols]);
  const combos = gridSize(ranges, props);
  const maxIterN = Number(maxIter);

  const formError = useMemo(() => {
    if (!strategyId) return "Select a strategy";
    if (symbolList.length === 0 && !fno.enabled) return "Enter at least one symbol (or enable F&O)";
    if (!from || !to) return "Pick a date range";
    if (from > to) return "From must be on/before To";
    if (!(Number(capital) > 0)) return "Capital must be > 0";
    if (!(Number.isInteger(maxIterN) && maxIterN >= 1 && maxIterN <= 5000)) return "Max iterations must be 1–5000";
    if (kind === "optimize" && !(Number(holdout) >= 0 && Number(holdout) < 50)) return "Hold-out must be 0–49 %";
    if (kind === "walk_forward") {
      if (!(Number(windows) >= 2 && Number(windows) <= 20)) return "Windows must be 2–20";
      if (!(Number(trainRatio) >= 30 && Number(trainRatio) <= 90)) return "Train share must be 30–90 %";
    }
    return rangesError(ranges, props) ?? sizingError(sizing) ?? fillError(fill) ?? universeError(universe) ?? fnoError(fno, timeframe);
  }, [strategyId, symbolList, from, to, capital, maxIterN, kind, holdout, windows, trainRatio, ranges, props, sizing, fill, universe, fno, timeframe]);

  const buildBody = (): ResearchBody => {
      const base: BacktestBody = {
        strategy_id: strategyId,
        symbols: symbolList.map((symbol) => ({ symbol, segment: "NSE_EQ", instrument: "EQUITY" })),
        timeframe, from, to, initial_capital: capital, slippage_bps: Number(slippage), params,
        allow_overnight: overnight, force_intraday_squareoff: squareoff, risk: {},
        sizing: toPayload(sizing), fill_model: toFillPayload(fill),
        universe: toUniversePayload(universe), adjust_volume: adjustVolume, fno: toFnoPayload(fno),
      };
      const body: ResearchBody = {
        kind, base, param_ranges: toRangesPayload(ranges, props), method, max_iterations: maxIterN,
        objective, seed: Number(seed),
        ...(kind === "optimize"
          ? { holdout_pct: Number(holdout) }
          : { n_windows: Number(windows), train_ratio: Number(trainRatio) / 100, wf_mode: wfMode, purge_bars: Number(purge) }),
      };
      return body;
  };
  const binding = usePreregBinding(strategyId);
  const trial = useTrialPreview("research", formError ? null : buildBody());
  const runM = useMutation({
    mutationFn: () => v1.runResearch(buildBody()),
    onSuccess: (r) => {
      showToast(`Queued ${r.run_id}${r.holdout_read ? " — read the hold-out window" : ""}`, "ok");
      setSelected(r.run_id);
      void qc.invalidateQueries({ queryKey: ["v1", "research"] });
      void qc.invalidateQueries({ queryKey: ["v1", "jobs"] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const deleteM = useMutation({
    mutationFn: (id: string) => v1.deleteResearch(id),
    onSuccess: (_r, id) => {
      showToast(`Deleted ${id}`, "ok");
      if (selected === id) setSelected(null);
      void qc.invalidateQueries({ queryKey: ["v1", "research"] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });

  const noStrategies = strategiesQ.isSuccess && strategies.length === 0;
  const setRange = (name: string, patch: Partial<RangeRows[string]>) => setRanges({ ...ranges, [name]: { ...ranges[name], ...patch } });

  return (
    <HGrid>
      <HCell span={12}><PipelinePanel /></HCell>
      <HCell span={12}>
      <div className="panel">
        <div className="panel-head"><span>EXPLORE — OPTIMISER & WALK-FORWARD</span><span className="muted">F12</span></div>
        <div className="panel-body stack">
          {strategiesQ.isPending && <Loading />}
          {strategiesQ.isError && <ErrorCard err={strategiesQ.error} onRetry={() => void strategiesQ.refetch()} />}
          {noStrategies && <div className="mono muted">NO STRATEGIES REGISTERED — register a plugin first (docs/guides/strategy-plugins.md).</div>}
          <fieldset disabled={noStrategies || strategiesQ.isPending} className="u-b-0 u-p-0 u-m-0">
            <div className="config-form-grid">
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("STRATEGY")}
                <select className="select" value={strategyId} onChange={(e) => setStrategyId(e.target.value)}>
                  {strategies.map((s) => <option key={s.strategy_id} value={s.strategy_id}>{s.name} v{s.version}</option>)}
                </select>
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MODE")}
                <select className="select" data-testid="research-kind" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
                  <option value="optimize">Optimise (find best parameters)</option>
                  <option value="walk_forward">Walk-forward (re-optimise on rolling windows)</option>
                </select>
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SYMBOLS (comma separated)")}
                <input className="input" placeholder="RELIANCE, TCS" value={symbols} onChange={(e) => setSymbols(e.target.value)} />
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("TIMEFRAME")}
                <select className="select" value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
                  {TIMEFRAMES.map((t) => <option key={t}>{t}</option>)}
                </select>
              </label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("FROM")}<input className="input" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("TO")}<input className="input" type="date" value={to} max={holdoutMax(binding.data)} title={holdoutMax(binding.data) ? `Locked from ${binding.data?.holdout_start} until ${binding.data?.prereg} passes §6.2` : undefined} onChange={(e) => setTo(e.target.value)} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("CAPITAL ₹")}<input className="input" inputMode="decimal" value={capital} onChange={(e) => setCapital(e.target.value)} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SLIPPAGE (bps)")}<input className="input" inputMode="decimal" value={slippage} onChange={(e) => setSlippage(e.target.value)} /></label>
              <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
                <input type="checkbox" checked={overnight} onChange={(e) => setOvernight(e.target.checked)} />{lbl("ALLOW OVERNIGHT")}
              </label>
              <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
                <input type="checkbox" checked={squareoff} onChange={(e) => setSquareoff(e.target.checked)} />{lbl("FORCE INTRADAY SQUARE-OFF")}
              </label>
            </div>

            <div className="mt-3">
              {lbl("SEARCH")}
              <div className="config-form-grid">
                <label className="u-d-flex u-fd-column u-gap-3px">{lbl("OBJECTIVE (maximise)")}
                  <select className="select" value={objective} onChange={(e) => setObjective(e.target.value)}>
                    {OBJECTIVES.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                  </select>
                </label>
                <label className="u-d-flex u-fd-column u-gap-3px">{lbl("METHOD")}
                  <select className="select" value={method} onChange={(e) => setMethod(e.target.value as typeof method)}>
                    <option value="grid">Grid (sampled if larger than max)</option>
                    <option value="random">Random</option>
                  </select>
                </label>
                <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MAX ITERATIONS")}<input className="input" inputMode="numeric" value={maxIter} onChange={(e) => setMaxIter(e.target.value)} /></label>
                <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SEED (same seed = same sample)")}<input className="input" inputMode="numeric" value={seed} onChange={(e) => setSeed(e.target.value)} /></label>
                {kind === "optimize" && (
                  <label className="u-d-flex u-fd-column u-gap-3px">{lbl("HOLD-OUT % (unseen tail, 0 = none)")}
                    <input className="input" data-testid="research-holdout" inputMode="decimal" value={holdout} onChange={(e) => setHoldout(e.target.value)} />
                  </label>
                )}
                {kind === "walk_forward" && (
                  <>
                    <label className="u-d-flex u-fd-column u-gap-3px">{lbl("WINDOWS (2–20)")}<input className="input" inputMode="numeric" value={windows} onChange={(e) => setWindows(e.target.value)} /></label>
                    <label className="u-d-flex u-fd-column u-gap-3px">{lbl("FIRST TRAIN SHARE %")}<input className="input" inputMode="decimal" value={trainRatio} onChange={(e) => setTrainRatio(e.target.value)} /></label>
                    <label className="u-d-flex u-fd-column u-gap-3px">{lbl("WINDOW TYPE")}
                      <select className="select" value={wfMode} onChange={(e) => setWfMode(e.target.value as typeof wfMode)}>
                        <option value="rolling">Rolling (fixed-length train)</option>
                        <option value="anchored">Anchored (expanding train)</option>
                      </select>
                    </label>
                    <label className="u-d-flex u-fd-column u-gap-3px">{lbl("PURGE BARS (gap train→test)")}<input className="input" inputMode="numeric" value={purge} onChange={(e) => setPurge(e.target.value)} /></label>
                  </>
                )}
              </div>
            </div>

            <div className="mt-3">
              {lbl("PARAMETERS TO SEARCH — tick the ones to vary; the rest keep the fixed values below")}
              {schemaQ.isError && <ErrorCard err={schemaQ.error} onRetry={() => void schemaQ.refetch()} />}
              <table className="term-table" data-testid="ranges">
                <thead><tr><th /><th>PARAM</th><th>MIN</th><th>MAX</th><th>STEP / VALUES</th></tr></thead>
                <tbody>
                  {Object.entries(ranges).map(([name, r]) => (
                    <tr key={name}>
                      <td><input type="checkbox" aria-label={`search ${name}`} checked={r.include} onChange={(e) => setRange(name, { include: e.target.checked })} /></td>
                      <td className="mono">{name}</td>
                      {r.values ? (
                        <td className="mono muted" colSpan={3}>{r.values.map(String).join(", ")}</td>
                      ) : (
                        (["min", "max", "step"] as const).map((k) => (
                          <td key={k}><input className="input u-w-90px" inputMode="decimal" value={r[k]} onChange={(e) => setRange(name, { [k]: e.target.value })} /></td>
                        ))
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="mono muted u-fs-micro u-mt-4px" data-testid="combos">
                {combos > 0 ? `${combos.toLocaleString()} combinations${combos > maxIterN ? ` — will sample ${maxIterN} (seeded)` : ""}` : "no parameters selected"}
              </div>
            </div>

            <div className="mt-3">
              {lbl("FIXED STRATEGY PARAMETERS (used for anything not searched)")}
              {schemaQ.data && <SchemaForm properties={props} value={params} onChange={setParams} />}
            </div>
            <div className="mt-3"><SizingFields value={sizing} onChange={setSizing} /></div>
            <div className="mt-3"><FillModelFields value={fill} onChange={setFill} /></div>
            <div className="mt-3"><UniverseFields value={universe} onChange={setUniverse} adjustVolume={adjustVolume} onAdjustVolume={setAdjustVolume} /></div>
            <div className="mt-3"><FnoFields value={fno} onChange={setFno} /></div>

            <div className="u-mt-10px u-d-flex u-gap-10px u-ai-center">
              <button className="btn btn-amber" disabled={Boolean(formError) || runM.isPending || trial.data?.locked === true} onClick={() => runM.mutate()}>
                {runM.isPending ? "QUEUEING…" : kind === "optimize" ? "RUN OPTIMISATION" : "RUN WALK-FORWARD"}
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
        <JobsPanel maxHeight={160} />
      </div>
      </HCell>
      <HCell span={8}>
      <div className="panel">
        <div className="panel-head"><span>RESEARCH HISTORY</span></div>
        <div className="panel-body u-ov-auto">
          {historyQ.isError && <ErrorCard err={historyQ.error} onRetry={() => void historyQ.refetch()} />}
          {historyQ.data && historyQ.data.items.length === 0 && <div className="mono muted">No research runs yet.</div>}
          {historyQ.data && historyQ.data.items.length > 0 && (
            <table className="term-table">
              <thead><tr><th>RUN</th><th>KIND</th><th>STRATEGY</th><th>SYMBOLS</th><th>BEST / OOS SHARPE</th><th>CREATED</th><th /></tr></thead>
              <tbody>
                {historyQ.data.items.map((r) => (
                  <tr key={r.run_id} className={selected === r.run_id ? "active" : ""}>
                    <td className="mono cyan">{r.run_id}</td><td className="mono">{r.kind}</td>
                    <td className="mono">{r.strategy_id}</td><td className="mono">{r.symbols.join(", ")}</td>
                    <td className="mono r">{num(r.kind === "optimize" ? r.best_objective : r.oos_sharpe)}</td>
                    <td className="mono">{r.created_at?.slice(0, 16).replace("T", " ")}</td>
                    <td className="u-ws-nowrap">
                      <button className="btn btn-xs" onClick={() => setSelected(r.run_id)}>OPEN</button>{" "}
                      <button className="btn btn-xs btn-neg" disabled={deleteM.isPending}
                        onClick={() => { if (window.confirm(`Delete ${r.run_id}?`)) deleteM.mutate(r.run_id); }}>DEL</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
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
