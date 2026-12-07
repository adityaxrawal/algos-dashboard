import { PipelinePanel } from "./PipelinePanel";
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type ResearchBody, type ResearchResult } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { EquityChart } from "../backtest/EquityChart";
import {
  ExecutionModelFields,
  KpiTile as Tile,
  QueueCell,
  ResultsCell,
  RunCapitalCostFields,
  RunDateTimeframeFields,
  RunHistoryActions,
  SetupPanel,
  StrategySchemaSection,
  buildBaseBacktestBody,
  useDeleteRun,
  useQueueRun,
  useRunFormState,
  useStrategyCatalog,
  useTrialPreview,
} from "../shared/StrategyFormParts";
import { fnoError } from "../fnoValidation";
import { universeError } from "../universe";
import { fillError } from "../fillModel";
import { sizingError } from "../sizing";
import { defaultRanges, gridSize, rangesError, toRangesPayload } from "./researchForm";
import type { RangeRows } from "./researchTypes";
import { verdict } from "./researchVerdict";
import { HCell, HGrid } from "../../components/ui";
import { DataTable } from "../../components/ui/DataTable";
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

const VERDICT_LABEL: Record<string, string> = {
  good: "PASSES SCREEN",
  bad: "LIKELY OVERFIT",
};

function VerdictBanner({ ov }: { ov: ResearchResult["overfitting"] | null }) {
  const v = verdict(ov);
  const label = VERDICT_LABEL[v.level] ?? "UNPROVEN";
  return (
    <div className="mono" data-testid="verdict" style={{ borderLeft: `3px solid ${LEVEL_COLOR[v.level]}`, paddingLeft: 8 }}>
      <b style={{ color: LEVEL_COLOR[v.level] }}>{label}</b> — {v.text}
    </div>
  );
}

function formatInfoSub(info: ResearchResult["info"]): string | undefined {
  if (!info) return undefined;
  const sampled = info.sampled ? ` sample of ${info.grid_size}` : "";
  return `${info.method}${sampled} · seed ${info.seed}`;
}

function pctText(v: number | null | undefined): string {
  return v != null ? `${(v * 100).toFixed(0)}%` : "—";
}

function HoldoutTile({ holdout }: { holdout: ResearchResult["holdout"] }) {
  if (!holdout) return null;
  const sub = `in-sample ${num(holdout.in_sample_objective)} · ${holdout.n_trades} trades · from ${holdout.start.slice(0, 10)}`;
  return <Tile label="HOLD-OUT (UNSEEN)" value={num(holdout.objective)} sub={sub} />;
}

function OverfittingTiles({ ov }: { ov: ResearchResult["overfitting"] | null }) {
  if (!ov) {
    return (
      <>
        <Tile label="DEFLATED SHARPE" value="—" />
        <Tile label="PROB. OF OVERFITTING" value="—" sub="CSCV, lower is better" />
        <Tile label="PLATEAU SCORE" value="—" sub="neighbours ÷ best, higher is better" />
      </>
    );
  }
  const plateau = ov.plateau_score != null ? num(ov.plateau_score, 2) : "—";
  return (
    <>
      <Tile label="DEFLATED SHARPE" value={num(ov.deflated_sharpe, 2)} sub={`PSR vs 0: ${num(ov.psr_vs_zero, 2)}`} />
      <Tile label="PROB. OF OVERFITTING" value={pctText(ov.pbo)} sub="CSCV, lower is better" />
      <Tile label="PLATEAU SCORE" value={plateau} sub="neighbours ÷ best, higher is better" />
    </>
  );
}

function bestAndTrialsMeta(r: ResearchResult, trialCount: number) {
  const bestObj = r.best ? num(r.best.objective) : "—";
  const bestSub = r.best ? paramText(r.best.params) : "—";
  const trialsVal = String(r.info ? r.info.n : trialCount);
  return { bestObj, bestSub, trialsVal };
}

function OptimizeTiles({ r, trialCount }: { r: ResearchResult; trialCount: number }) {
  const { bestObj, bestSub, trialsVal } = bestAndTrialsMeta(r, trialCount);
  return (
    <div className="grid-4">
      <Tile label={`BEST ${r.objective.toUpperCase()}`} value={bestObj} sub={bestSub} />
      <OverfittingTiles ov={r.overfitting ?? null} />
      <Tile label="TRIALS" value={trialsVal} sub={formatInfoSub(r.info)} />
      <HoldoutTile holdout={r.holdout} />
    </div>
  );
}

type TrialRowItem = NonNullable<ResearchResult["trials"]>[number];

function isBestTrial(t: TrialRowItem, best: ResearchResult["best"]) {
  if (t === best) return true;
  return best ? t.params === best.params : false;
}

function TrialRow({ t, i, best }: { t: TrialRowItem; i: number; best: ResearchResult["best"] }) {
  const cls = isBestTrial(t, best) ? "active" : "";
  const errMark = t.error ? " ⚠" : "";
  return (
    <tr className={cls} title={t.error ?? undefined}>
      <td className="mono">{i + 1}</td>
      <td className="mono">{paramText(t.params)}{errMark}</td>
      <td className="mono r">{num(t.objective)}</td>
      <td className="mono r">{t.n_trades}</td>
      <td className="mono r">{num(t.metrics.total_return_pct, 2)}</td>
      <td className="mono r">{num(t.metrics.max_drawdown_pct, 2)}</td>
      <td className="mono r">{num(t.metrics.sharpe, 2)}</td>
    </tr>
  );
}

function SensitivityGrid({ objective, sensitivity }: { objective: string; sensitivity: NonNullable<ResearchResult["sensitivity"]> }) {
  return (
    <div className="grid-2">
      {Object.entries(sensitivity).map(([name, rows]) => (
        <div key={name}>
          {lbl(`SENSITIVITY — mean ${objective} by ${name}`)}
          <table className="term-table">
            <tbody>
              {rows.map((x) => (
                <tr key={String(x.value)}>
                  <td className="mono">{String(x.value)}</td>
                  <td className="mono r">{num(x.mean_objective)}</td>
                  <td className="mono muted r">n={x.n}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  );
}

function TrialsToggleBtn({ count, all, onToggle }: { count: number; all: boolean; onToggle: () => void }) {
  if (count <= 20) return null;
  const label = all ? "SHOW TOP 20" : `SHOW ALL ${count}`;
  return <button className="btn btn-xs" onClick={onToggle}>{label}</button>;
}

function OptimizeResults({ r }: { r: ResearchResult }) {
  const [all, setAll] = useState(false);
  const trials = useMemo(
    () => [...(r.trials ?? [])].sort((a, b) => (b.objective ?? -Infinity) - (a.objective ?? -Infinity)),
    [r.trials],
  );
  const shown = all ? trials : trials.slice(0, 20);
  return (
    <div className="stack" data-testid="optimize-results">
      <VerdictBanner ov={r.overfitting ?? null} />
      <OptimizeTiles r={r} trialCount={trials.length} />
      <div className="u-ov-auto u-maxh-340px">
        <table className="term-table">
          <thead><tr><th>#</th><th>PARAMS</th><th>{r.objective.toUpperCase()}</th><th>TRADES</th><th>RETURN %</th><th>MAX DD %</th><th>SHARPE</th></tr></thead>
          <tbody>
            {shown.map((t, i) => <TrialRow key={i} t={t} i={i} best={r.best} />)}
          </tbody>
        </table>
      </div>
      <TrialsToggleBtn count={trials.length} all={all} onToggle={() => setAll(!all)} />
      {r.sensitivity && <SensitivityGrid objective={r.objective} sensitivity={r.sensitivity} />}
    </div>
  );
}

function ParamStabilityTable({ stability }: { stability: NonNullable<ResearchResult["param_stability"]> }) {
  return (
    <div>
      {lbl("PARAMETER STABILITY — a robust strategy picks similar values in every fold")}
      <table className="term-table">
        <thead><tr><th>PARAM</th><th>CHOSEN PER FOLD</th><th>DISTINCT</th><th>MOST COMMON</th></tr></thead>
        <tbody>
          {Object.entries(stability).map(([k, p]) => (
            <tr key={k}>
              <td className="mono">{k}</td>
              <td className="mono">{p.values.map(String).join(", ")}</td>
              <td className="mono r">{p.distinct}</td>
              <td className="mono">{String(p.mode)} ({pctText(p.mode_share)})</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function WfSummaryTiles({ s, objective }: { s: NonNullable<ResearchResult["summary"]>; objective: string }) {
  return (
    <div className="grid-4">
      <Tile label="OOS SHARPE" value={num(s.oos_sharpe, 2)} sub="stitched, excess of risk-free" />
      <Tile label="OOS RETURN %" value={num(s.oos_total_return_pct, 2)} />
      <Tile label="DEGRADATION" value={num(s.degradation_ratio, 2)} sub={`OOS ÷ IS ${objective} (1.0 = no decay)`} />
      <Tile label="PROFITABLE FOLDS" value={`${s.profitable_folds}/${s.n_folds}`} sub={`mean IS ${num(s.mean_is_objective, 2)} · OOS ${num(s.mean_oos_objective, 2)}`} />
    </div>
  );
}

function OosEquityBlock({ oosEquity }: { oosEquity: ResearchResult["oos_equity"] }) {
  const points = (oosEquity ?? []).map(([ts, equity]) => ({ ts, equity }));
  if (points.length <= 1) return null;
  return <div><div className="muted mono fs-micro">STITCHED OUT-OF-SAMPLE EQUITY</div><EquityChart points={points} /></div>;
}

function WalkForwardResults({ r }: { r: ResearchResult }) {
  const s = r.summary;
  const folds = r.folds ?? [];
  return (
    <div className="stack" data-testid="wf-results">
      {s && <WfSummaryTiles s={s} objective={r.objective} />}
      <OosEquityBlock oosEquity={r.oos_equity} />
      <table className="term-table">
        <thead><tr><th>FOLD</th><th>TRAIN</th><th>TEST</th><th>CHOSEN PARAMS</th><th>IS</th><th>OOS</th><th>OOS TRADES</th></tr></thead>
        <tbody>
          {folds.map((f) => (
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
      {r.param_stability && <ParamStabilityTable stability={r.param_stability} />}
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

function researchDateError(from: string, to: string): string | null {
  if (!from || !to) return "Pick a date range";
  if (from > to) return "From must be on/before To";
  return null;
}

function symbolSourceError(f: ReturnType<typeof useRunFormState>): string | null {
  if (f.symbolList.length > 0 || f.fno.enabled) return null;
  return "Enter at least one symbol (or enable F&O)";
}

function baseResearchError(f: ReturnType<typeof useRunFormState>): string | null {
  if (!f.strategyId) return "Select a strategy";
  const checks = [
    symbolSourceError(f),
    researchDateError(f.from, f.to),
    Number(f.capital) > 0 ? null : "Capital must be > 0",
  ];
  return checks.find(Boolean) ?? null;
}

function windowsError(windows: string): string | null {
  const w = Number(windows);
  return w >= 2 && w <= 20 ? null : "Windows must be 2–20";
}

function walkForwardModeError(windows: string, trainRatio: string): string | null {
  const wErr = windowsError(windows);
  if (wErr) return wErr;
  const tr = Number(trainRatio);
  return tr >= 30 && tr <= 90 ? null : "Train share must be 30–90 %";
}

function optimizeModeError(holdout: string): string | null {
  const h = Number(holdout);
  return h >= 0 && h < 50 ? null : "Hold-out must be 0–49 %";
}

function isValidMaxIter(n: number) {
  return Number.isInteger(n) && n >= 1 && n <= 5000;
}

function modeResearchError(
  kind: "optimize" | "walk_forward",
  maxIterN: number,
  holdout: string,
  windows: string,
  trainRatio: string,
): string | null {
  if (!isValidMaxIter(maxIterN)) return "Max iterations must be 1–5000";
  return kind === "optimize" ? optimizeModeError(holdout) : walkForwardModeError(windows, trainRatio);
}

function modelResearchError(ranges: RangeRows, props: Parameters<typeof rangesError>[1], f: ReturnType<typeof useRunFormState>): string | null {
  const checks = [rangesError(ranges, props), sizingError(f.sizing), fillError(f.fill), universeError(f.universe), fnoError(f.fno, f.timeframe)];
  return checks.find(Boolean) ?? null;
}

type WalkForwardProps = {
  windows: string; setWindows: (v: string) => void;
  trainRatio: string; setTrainRatio: (v: string) => void;
  wfMode: "rolling" | "anchored"; setWfMode: (v: "rolling" | "anchored") => void;
  purge: string; setPurge: (v: string) => void;
};

type SearchModeProps = WalkForwardProps & {
  kind: "optimize" | "walk_forward";
  holdout: string; setHoldout: (v: string) => void;
};

type SearchBaseProps = {
  objective: string; setObjective: (v: string) => void;
  method: "grid" | "random"; setMethod: (v: "grid" | "random") => void;
  maxIter: string; setMaxIter: (v: string) => void;
  seed: string; setSeed: (v: string) => void;
};

function WalkForwardFields({
  windows, setWindows, trainRatio, setTrainRatio, wfMode, setWfMode, purge, setPurge,
}: WalkForwardProps) {
  return (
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
  );
}

function SearchModeFields(p: SearchModeProps) {
  if (p.kind === "optimize") {
    return (
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("HOLD-OUT % (unseen tail, 0 = none)")}
        <input className="input" data-testid="research-holdout" inputMode="decimal" value={p.holdout} onChange={(e) => p.setHoldout(e.target.value)} />
      </label>
    );
  }
  return (
    <WalkForwardFields
      windows={p.windows} setWindows={p.setWindows} trainRatio={p.trainRatio} setTrainRatio={p.setTrainRatio}
      wfMode={p.wfMode} setWfMode={p.setWfMode} purge={p.purge} setPurge={p.setPurge}
    />
  );
}

function SearchBaseFields({
  objective, setObjective, method, setMethod, maxIter, setMaxIter, seed, setSeed,
}: SearchBaseProps) {
  return (
    <>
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
    </>
  );
}

function SearchOptionsSection({
  kind, objective, setObjective, method, setMethod, maxIter, setMaxIter, seed, setSeed,
  holdout, setHoldout, windows, setWindows, trainRatio, setTrainRatio, wfMode, setWfMode, purge, setPurge,
}: SearchBaseProps & SearchModeProps) {
  return (
    <div className="mt-3">
      {lbl("SEARCH")}
      <div className="config-form-grid">
        <SearchBaseFields
          objective={objective} setObjective={setObjective} method={method} setMethod={setMethod}
          maxIter={maxIter} setMaxIter={setMaxIter} seed={seed} setSeed={setSeed}
        />
        <SearchModeFields
          kind={kind} holdout={holdout} setHoldout={setHoldout}
          windows={windows} setWindows={setWindows} trainRatio={trainRatio} setTrainRatio={setTrainRatio}
          wfMode={wfMode} setWfMode={setWfMode} purge={purge} setPurge={setPurge}
        />
      </div>
    </div>
  );
}

function RangeTableSection({
  ranges,
  setRange,
  combos,
  maxIterN,
  schemaQ,
}: {
  ranges: RangeRows;
  setRange: (name: string, patch: Partial<RangeRows[string]>) => void;
  combos: number;
  maxIterN: number;
  schemaQ: { isError: boolean; error: unknown; refetch: () => Promise<unknown> };
}) {
  const sampleNote = combos > maxIterN ? ` — will sample ${maxIterN} (seeded)` : "";
  return (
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
        {combos > 0 ? `${combos.toLocaleString()} combinations${sampleNote}` : "no parameters selected"}
      </div>
    </div>
  );
}

function ResearchHistoryPanel({
  selected,
  onSelect,
  deleteBusy,
  onDelete,
}: {
  selected: string | null;
  onSelect: (id: string) => void;
  deleteBusy: boolean;
  onDelete: (id: string) => void;
}) {
  const historyQ = useQuery({ queryKey: ["v1", "research"], queryFn: v1.researchList, refetchInterval: 4_000 });
  return (
    <HCell span={8}>
      <div className="panel">
        <div className="panel-head"><span>RESEARCH HISTORY</span></div>
        <div className="panel-body u-ov-auto">
          <DataTable
            query={historyQ}
            items={historyQ.data?.items}
            emptyText="No research runs yet."
            headers={["RUN", "KIND", "STRATEGY", "SYMBOLS", "BEST / OOS SHARPE", "CREATED", ""]}
            renderRow={(r) => (
              <tr key={r.run_id} className={selected === r.run_id ? "active" : ""}>
                <td className="mono cyan">{r.run_id}</td><td className="mono">{r.kind}</td>
                <td className="mono">{r.strategy_id}</td><td className="mono">{r.symbols.join(", ")}</td>
                <td className="mono r">{num(r.kind === "optimize" ? r.best_objective : r.oos_sharpe)}</td>
                <td className="mono">{r.created_at?.slice(0, 16).replace("T", " ")}</td>
                <RunHistoryActions
                  onOpen={() => onSelect(r.run_id)}
                  onDelete={() => onDelete(r.run_id)}
                  deleteBusy={deleteBusy}
                  confirmText={`Delete ${r.run_id}?`}
                />
              </tr>
            )}
          />
        </div>
      </div>
    </HCell>
  );
}

function ResearchSelectedResult({ runId }: { runId: string | null }) {
  return <ResultsCell show={Boolean(runId)}>{runId && <Results runId={runId} />}</ResultsCell>;
}

type ResearchSearchOpts = {
  objective: string; method: "grid" | "random"; maxIterN: number; seed: string;
  holdout: string; windows: string; trainRatio: string; wfMode: "rolling" | "anchored"; purge: string;
};

type ResearchBuildArgs = {
  f: ReturnType<typeof useRunFormState>;
  kind: "optimize" | "walk_forward";
  ranges: RangeRows;
  props: Parameters<typeof rangesError>[1];
  opts: ResearchSearchOpts;
};

function buildResearchBody({ f, kind, ranges, props, opts }: ResearchBuildArgs): ResearchBody {
  const base = buildBaseBacktestBody(f, {
    symbols: f.symbolList.map((symbol) => ({ symbol, segment: "NSE_EQ", instrument: "EQUITY" })),
  });
  const modeFields = kind === "optimize"
    ? { holdout_pct: Number(opts.holdout) }
    : { n_windows: Number(opts.windows), train_ratio: Number(opts.trainRatio) / 100, wf_mode: opts.wfMode, purge_bars: Number(opts.purge) };
  return {
    kind, base, param_ranges: toRangesPayload(ranges, props), method: opts.method,
    max_iterations: opts.maxIterN, objective: opts.objective, seed: Number(opts.seed), ...modeFields,
  };
}

function useResearchSchemaSync(
  schemaData: { defaults: Record<string, unknown>; schema: { properties?: Parameters<typeof rangesError>[1] } } | undefined,
  setParams: React.Dispatch<React.SetStateAction<Record<string, unknown>>>,
  setRanges: React.Dispatch<React.SetStateAction<RangeRows>>,
) {
  const props = useMemo(() => schemaData?.schema.properties ?? {}, [schemaData?.schema.properties]);
  useEffect(() => {
    if (!schemaData) return;
    setParams({ ...schemaData.defaults });
    setRanges(defaultRanges(schemaData.schema.properties ?? {}));
  }, [schemaData, setParams, setRanges]);
  return props;
}

function useResearchExecution(
  args: ResearchBuildArgs,
  selected: string | null,
  setSelected: (id: string | null) => void,
) {
  const { f, kind, ranges, props, opts } = args;
  const formError = baseResearchError(f)
    ?? modeResearchError(kind, opts.maxIterN, opts.holdout, opts.windows, opts.trainRatio)
    ?? modelResearchError(ranges, props, f);
  const body = formError ? null : buildResearchBody(args);
  const trial = useTrialPreview("research", body);
  const runM = useQueueRun(
    () => v1.runResearch(buildResearchBody(args)),
    (r) => `Queued ${r.run_id}${r.holdout_read ? " — read the hold-out window" : ""}`,
    [["v1", "research"], ["v1", "jobs"]],
    setSelected,
  );
  const deleteM = useDeleteRun((id) => v1.deleteResearch(id), ["v1", "research"], selected, setSelected);
  return { formError, trial, runM, deleteM };
}

function ResearchModeSymbols({
  kind,
  setKind,
  symbols,
  setSymbols,
}: {
  kind: "optimize" | "walk_forward";
  setKind: (k: "optimize" | "walk_forward") => void;
  symbols: string;
  setSymbols: (s: string) => void;
}) {
  return (
    <>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MODE")}
        <select className="select" data-testid="research-kind" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
          <option value="optimize">Optimise (find best parameters)</option>
          <option value="walk_forward">Walk-forward (re-optimise on rolling windows)</option>
        </select>
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SYMBOLS (comma separated)")}
        <input className="input" placeholder="RELIANCE, TCS" value={symbols} onChange={(e) => setSymbols(e.target.value)} />
      </label>
    </>
  );
}

function useResearchOptions() {
  const [kind, setKind] = useState<"optimize" | "walk_forward">("optimize");
  const [objective, setObjective] = useState("sharpe");
  const [method, setMethod] = useState<"grid" | "random">("grid");
  const [maxIter, setMaxIter] = useState("200");
  const [seed, setSeed] = useState("7");
  const [holdout, setHoldout] = useState("0");
  const [windows, setWindows] = useState("5");
  const [trainRatio, setTrainRatio] = useState("70");
  const [wfMode, setWfMode] = useState<"rolling" | "anchored">("rolling");
  const [purge, setPurge] = useState("0");
  return {
    kind, setKind, objective, setObjective, method, setMethod,
    maxIter, setMaxIter, seed, setSeed, holdout, setHoldout,
    windows, setWindows, trainRatio, setTrainRatio, wfMode, setWfMode, purge, setPurge,
  };
}

export function ResearchView() {
  const f = useRunFormState();
  const { strategiesQ, strategies, noStrategies, schemaQ } = useStrategyCatalog(f.strategyId, f.setStrategyId);
  const o = useResearchOptions();
  const [ranges, setRanges] = useState<RangeRows>({});
  const [selected, setSelected] = useState<string | null>(null);

  const props = useResearchSchemaSync(schemaQ.data, f.setParams, setRanges);
  const maxIterN = Number(o.maxIter);
  const opts = {
    objective: o.objective, method: o.method, maxIterN, seed: o.seed,
    holdout: o.holdout, windows: o.windows, trainRatio: o.trainRatio, wfMode: o.wfMode, purge: o.purge,
  };
  const { formError, trial, runM, deleteM } = useResearchExecution(
    { f, kind: o.kind, ranges, props, opts },
    selected,
    setSelected,
  );
  const setRange = (name: string, patch: Partial<RangeRows[string]>) => setRanges({ ...ranges, [name]: { ...ranges[name], ...patch } });
  const submitLabel = o.kind === "optimize" ? "RUN OPTIMISATION" : "RUN WALK-FORWARD";

  return (
    <HGrid>
      <HCell span={12}><PipelinePanel /></HCell>
      <SetupPanel
        title="EXPLORE — OPTIMISER & WALK-FORWARD"
        shortcut="F12"
        strategiesQ={strategiesQ}
        strategies={strategies}
        strategyId={f.strategyId}
        onStrategyId={f.setStrategyId}
        noStrategies={noStrategies}
        emptyMessage="NO STRATEGIES REGISTERED — register a plugin first (docs/guides/strategy-plugins.md)."
        submitLabel={submitLabel}
        runM={runM}
        trial={trial}
        formError={formError}
        gridChildren={
          <>
            <ResearchModeSymbols kind={o.kind} setKind={o.setKind} symbols={f.symbols} setSymbols={f.setSymbols} />
            <RunDateTimeframeFields timeframe={f.timeframe} onTimeframe={f.setTimeframe} from={f.from} onFrom={f.setFrom} to={f.to} onTo={f.setTo} toMax={f.toMax} toTitle={f.toTitle} />
            <RunCapitalCostFields capitalLabel="CAPITAL ₹" capital={f.capital} onCapital={f.setCapital} slippage={f.slippage} onSlippage={f.setSlippage} overnight={f.overnight} onOvernight={f.setOvernight} squareoff={f.squareoff} onSquareoff={f.setSquareoff} />
          </>
        }
      >
        <SearchOptionsSection
          kind={o.kind} objective={o.objective} setObjective={o.setObjective} method={o.method} setMethod={o.setMethod}
          maxIter={o.maxIter} setMaxIter={o.setMaxIter} seed={o.seed} setSeed={o.setSeed}
          holdout={o.holdout} setHoldout={o.setHoldout} windows={o.windows} setWindows={o.setWindows}
          trainRatio={o.trainRatio} setTrainRatio={o.setTrainRatio} wfMode={o.wfMode} setWfMode={o.setWfMode}
          purge={o.purge} setPurge={o.setPurge}
        />
        <RangeTableSection ranges={ranges} setRange={setRange} combos={gridSize(ranges, props)} maxIterN={maxIterN} schemaQ={schemaQ} />
        <StrategySchemaSection title="FIXED STRATEGY PARAMETERS (used for anything not searched)" schemaQ={schemaQ} params={f.params} onChange={f.setParams} />
        <ExecutionModelFields sizing={f.sizing} onSizing={f.setSizing} fill={f.fill} onFill={f.setFill} universe={f.universe} onUniverse={f.setUniverse} adjustVolume={f.adjustVolume} onAdjustVolume={f.setAdjustVolume} fno={f.fno} onFno={f.setFno} />
      </SetupPanel>
      <QueueCell maxHeight={160} />
      <ResearchHistoryPanel selected={selected} onSelect={setSelected} deleteBusy={deleteM.isPending} onDelete={(id) => deleteM.mutate(id)} />
      <ResearchSelectedResult runId={selected} />
    </HGrid>
  );
}
