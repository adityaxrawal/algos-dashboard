import { resolveParams } from "../utils/cloneParams";
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { formatError } from "../api/errors";
import {
  v1,
  type BacktestBody,
  type BacktestDetail,
  type BacktestRunRow,
} from "../api/v1";
import { useTerminalStore } from "../store/terminalStore";
import { BacktestResults, ComparePanel, fmtBacktestVal as fmt } from "./backtest/BacktestResults";
import {
  ExecutionModelFields,
  PresetSelect,
  QueueCell,
  ResultsCell,
  RiskLimitsFields,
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
} from "./shared/StrategyFormParts";
import { fromServerFno } from "./fno";
import { fnoError } from "./fnoValidation";
import { fromServerUniverse, universeError } from "./universe";
import { fromServerFill, fillError } from "./fillModel";
import { fromServer, sizingError } from "./sizing";
import { HCell, HGrid } from "../components/ui";
import { DataTable } from "../components/ui/DataTable";

/**
 * Backtest Lab (F4) — DASHBOARD_SPEC §6. Offers only what the engine/API
 * supports today (BacktestRequest): strategy params come from STR-03.
 */

const ACTIVE = new Set(["queued", "running"]);

interface HistFilter {
  strategy: string;
  status: string;
  from: string;
  to: string;
}

const nonEmpty = (v: string) => v || undefined;
const strOr = (v: unknown, fallback = "") => String(v ?? fallback);

function backtestQueryParams(filter: HistFilter, cursor?: string) {
  return {
    strategy: nonEmpty(filter.strategy),
    status: nonEmpty(filter.status),
    from: nonEmpty(filter.from),
    to: nonEmpty(filter.to),
    limit: 20,
    ...(cursor ? { cursor } : {}),
  };
}

function hasSymbolSource(f: ReturnType<typeof useRunFormState>, symbolMode: "typed" | "universe") {
  if (f.symbolList.length > 0 || f.fno.enabled) return true;
  return symbolMode === "universe" && Boolean(f.universe.name);
}

function oosSplitError(from: string, to: string, oosSplit: string): string | null {
  if (!oosSplit) return null;
  if (oosSplit <= from || oosSplit > to) return "OOS split must be after 'from' and on/before 'to'";
  return null;
}

function dateRangeError(from: string, to: string, oosSplit: string): string | null {
  if (!from || !to) return "Choose a date range";
  if (from > to) return "'from' must be on/before 'to'";
  return oosSplitError(from, to, oosSplit);
}

function baseBacktestError(
  f: ReturnType<typeof useRunFormState>,
  symbolMode: "typed" | "universe",
  oosSplit: string,
): string | null {
  if (!f.strategyId) return "Select a strategy";
  if (!hasSymbolSource(f, symbolMode)) {
    return "Enter at least one symbol (or select all members of a universe / enable F&O)";
  }
  return dateRangeError(f.from, f.to, oosSplit);
}

function capitalSlippageError(capital: string, slippage: string): string | null {
  if (!(Number(capital) > 0)) return "Capital must be > 0";
  const slip = Number(slippage);
  if (!(slip >= 0 && slip <= 1000)) return "Slippage must be 0–1000 bps";
  return null;
}

function numericBacktestError(f: ReturnType<typeof useRunFormState>): string | null {
  const checks = [
    capitalSlippageError(f.capital, f.slippage),
    sizingError(f.sizing),
    fillError(f.fill),
    universeError(f.universe),
    fnoError(f.fno, f.timeframe),
  ];
  return checks.find(Boolean) ?? null;
}

function parseRiskNumbers(risk: Record<string, string>): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [k, v] of Object.entries(risk)) {
    if (v !== "") out[k] = Number(v);
  }
  return out;
}

function resolveBodySymbols(f: ReturnType<typeof useRunFormState>, symbolMode: "typed" | "universe") {
  if (symbolMode === "universe" && f.universe.name) return [];
  return f.symbolList.map((symbol) => ({ symbol }));
}

function buildBacktestBody(
  f: ReturnType<typeof useRunFormState>,
  risk: Record<string, string>,
  symbolMode: "typed" | "universe",
  oosSplit: string,
  benchmark: string,
): BacktestBody {
  const cleanBench = benchmark.trim().toUpperCase();
  return buildBaseBacktestBody(f, {
    symbols: resolveBodySymbols(f, symbolMode),
    risk: parseRiskNumbers(risk),
    oos_split_date: oosSplit || null,
    benchmark: cleanBench || null,
  });
}

function applyBacktestConfig(
  c: BacktestDetail["config"],
  f: ReturnType<typeof useRunFormState>,
  setOosSplit: (v: string) => void,
  setBenchmark: (v: string) => void,
  setRisk: (v: Record<string, string>) => void,
) {
  f.setStrategyId(strOr(c.strategy_id));
  f.setSymbols((c.symbols ?? []).map((s) => s.symbol).join(", "));
  f.setTimeframe(strOr(c.timeframe, "daily"));
  f.setFrom(strOr(c.from));
  f.setTo(strOr(c.to));
  f.setCapital(strOr(c.initial_capital, "1000000"));
  f.setSlippage(strOr(c.slippage_bps, "5"));
  setOosSplit(strOr(c.oos_split_date));
  setBenchmark(strOr(c.benchmark));
  f.setOvernight(Boolean(c.allow_overnight));
  f.setSquareoff(Boolean(c.force_intraday_squareoff));
  setRisk(Object.fromEntries(Object.entries(c.risk ?? {}).map(([k, v]) => [k, String(v)])));
  f.setSizing(fromServer(c.sizing));
  f.setFill(fromServerFill(c.fill_model));
  f.setUniverse(fromServerUniverse(c.universe));
  f.setAdjustVolume(c.adjust_volume ?? true);
  f.setFno(fromServerFno(c.fno));
}

function HistoryFilterBar({
  histFilter,
  setHistFilter,
  strategies,
}: {
  histFilter: HistFilter;
  setHistFilter: React.Dispatch<React.SetStateAction<HistFilter>>;
  strategies: { strategy_id: string }[];
}) {
  return (
    <div className="u-d-flex u-gap-6px u-fw-wrap u-ai-center">
      <select className="select" value={histFilter.strategy} onChange={(e) => setHistFilter((f) => ({ ...f, strategy: e.target.value }))}>
        <option value="">All strategies</option>
        {strategies.map((s) => <option key={s.strategy_id} value={s.strategy_id}>{s.strategy_id}</option>)}
      </select>
      <select className="select" value={histFilter.status} onChange={(e) => setHistFilter((f) => ({ ...f, status: e.target.value }))}>
        <option value="">All statuses</option>
        <option value="completed">completed</option>
        <option value="running">running</option>
        <option value="failed">failed</option>
      </select>
      <input className="input" type="date" value={histFilter.from} onChange={(e) => setHistFilter((f) => ({ ...f, from: e.target.value }))} title="Created from" />
      <input className="input" type="date" value={histFilter.to} onChange={(e) => setHistFilter((f) => ({ ...f, to: e.target.value }))} title="Created to" />
    </div>
  );
}

function HistoryRow({
  r,
  selected,
  checked,
  noStrategies,
  onToggleCompare,
  onOpen,
  onDelete,
  onClone,
  deleteBusy,
}: {
  r: BacktestRunRow;
  selected: boolean;
  checked: boolean;
  noStrategies: boolean;
  onToggleCompare: (on: boolean) => void;
  onOpen: () => void;
  onDelete: () => void;
  onClone: () => void;
  deleteBusy: boolean;
}) {
  const m = r.metrics ?? {};
  return (
    <tr className={selected ? "active" : ""}>
      <td><input type="checkbox" checked={checked} onChange={(e) => onToggleCompare(e.target.checked)} /></td>
      <td className="mono cyan">{r.run_id}</td>
      <td className="mono">{r.strategy}</td>
      <td className="mono">{r.timeframe}</td>
      <td className="mono">{r.date_from}→{r.date_to}</td>
      <td className="mono">{r.status}</td>
      <td className="mono r">{fmt(m["total_return_pct"] ?? m["total_return"])}</td>
      <RunHistoryActions
        onOpen={onOpen}
        onDelete={onDelete}
        deleteBusy={deleteBusy}
        confirmText={`Delete ${r.run_id}? This removes its artifacts and cannot be undone.`}
        extra={<><button className="btn btn-xs" disabled={noStrategies} onClick={onClone}>CLONE</button>{" "}</>}
      />
    </tr>
  );
}

const wantedPreset = () => new URLSearchParams(window.location.search).get("preset");

function findWantedPreset(presets: { preset_id: string; params: Record<string, unknown> }[] | undefined) {
  const wanted = wantedPreset();
  return wanted ? presets?.find((p) => p.preset_id === wanted) : undefined;
}

function takePendingParams(
  ref: React.MutableRefObject<{ strategyId: string; params: Record<string, unknown> } | null>,
  strategyId: string,
) {
  const cur = ref.current;
  ref.current = null;
  return cur && cur.strategyId === strategyId ? cur.params : null;
}

function useBacktestPresetSync(
  strategyId: string,
  schemaDefaults: Record<string, unknown> | undefined,
  presets: { preset_id: string; params: Record<string, unknown> }[] | undefined,
  setParams: React.Dispatch<React.SetStateAction<Record<string, unknown>>>,
) {
  const pendingParams = useRef<{ strategyId: string; params: Record<string, unknown> } | null>(null);
  const presetsRef = useRef(presets);
  const presetApplied = useRef(false);
  useEffect(() => { presetsRef.current = presets; }, [presets]);

  useEffect(() => {
    if (!schemaDefaults) return;
    const pending = takePendingParams(pendingParams, strategyId);
    const preset = findWantedPreset(presetsRef.current);
    presetApplied.current = Boolean(preset) || pending !== null;
    setParams(resolveParams(schemaDefaults, preset?.params, pending));
  }, [schemaDefaults, strategyId, setParams]);

  useEffect(() => {
    const preset = findWantedPreset(presets);
    if (!preset || presetApplied.current) return;
    presetApplied.current = true;
    setParams((cur) => ({ ...cur, ...preset.params }));
  }, [presets, setParams]);

  return { pendingParams, presetApplied };
}

function useBacktestHistory(histFilter: HistFilter) {
  const [histExtra, setHistExtra] = useState<BacktestRunRow[]>([]);
  const [histCursor, setHistCursor] = useState<string | null>(null);

  const historyQ = useQuery({
    queryKey: ["v1", "backtests", histFilter],
    queryFn: () => v1.backtests(backtestQueryParams(histFilter)),
    refetchInterval: (q) => (q.state.data?.items.some((r) => ACTIVE.has(r.status)) ? 2_000 : 10_000),
  });
  useEffect(() => {
    setHistExtra([]);
    setHistCursor(historyQ.data?.has_more ? historyQ.data.next_cursor : null);
  }, [historyQ.data]);

  const historyItems = useMemo(() => [...(historyQ.data?.items ?? []), ...histExtra], [historyQ.data, histExtra]);
  const loadMoreRuns = async () => {
    if (!histCursor) return;
    const page = await v1.backtests(backtestQueryParams(histFilter, histCursor));
    setHistExtra((prev) => [...prev, ...page.items]);
    setHistCursor(page.has_more ? page.next_cursor : null);
  };
  return { historyQ, historyItems, histCursor, loadMoreRuns };
}

function SymbolSourceFields({
  f,
  symbolMode,
  setSymbolMode,
  benchmark,
  setBenchmark,
  oosSplit,
  setOosSplit,
}: {
  f: ReturnType<typeof useRunFormState>;
  symbolMode: "typed" | "universe";
  setSymbolMode: (m: "typed" | "universe") => void;
  benchmark: string;
  setBenchmark: (v: string) => void;
  oosSplit: string;
  setOosSplit: (v: string) => void;
}) {
  const universeActive = symbolMode === "universe" && Boolean(f.universe.name);
  const placeholder = universeActive ? `All members of ${f.universe.name}` : "RELIANCE, NIFTY, TCS";
  return (
    <>
      <label className="u-d-flex u-fd-column u-gap-3px">
        <span className="muted mono fs-micro">SYMBOLS (comma-separated; segment auto-resolved)</span>
        <input className="input" value={f.symbols} disabled={universeActive} placeholder={placeholder} onChange={(e) => f.setSymbols(e.target.value)} />
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">
        <span className="muted mono fs-micro">SYMBOL SOURCE</span>
        <select className="select" value={symbolMode} onChange={(e) => setSymbolMode(e.target.value as "typed" | "universe")}>
          <option value="typed">Typed symbols</option>
          <option value="universe">All members of universe</option>
        </select>
      </label>
      <RunDateTimeframeFields timeframe={f.timeframe} onTimeframe={f.setTimeframe} from={f.from} onFrom={f.setFrom} to={f.to} onTo={f.setTo} toMax={f.toMax} toTitle={f.toTitle} />
      <label className="u-d-flex u-fd-column u-gap-3px">
        <span className="muted mono fs-micro">BENCHMARK SYMBOL (optional, bars must be ingested)</span>
        <input className="input" data-testid="benchmark" placeholder="NIFTY" value={benchmark} onChange={(e) => setBenchmark(e.target.value)} />
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">
        <span className="muted mono fs-micro">OOS SPLIT DATE (optional)</span>
        <input className="input" type="date" value={oosSplit} onChange={(e) => setOosSplit(e.target.value)} />
      </label>
      <RunCapitalCostFields capital={f.capital} onCapital={f.setCapital} slippage={f.slippage} onSlippage={f.setSlippage} overnight={f.overnight} onOvernight={f.setOvernight} squareoff={f.squareoff} onSquareoff={f.setSquareoff} />
    </>
  );
}

function RunHistoryPanel({
  histFilter,
  setHistFilter,
  strategies,
  historyQ,
  historyItems,
  histCursor,
  loadMoreRuns,
  selected,
  setSelected,
  compare,
  setCompare,
  noStrategies,
  deleteM,
  onClone,
}: {
  histFilter: HistFilter;
  setHistFilter: React.Dispatch<React.SetStateAction<HistFilter>>;
  strategies: { strategy_id: string }[];
  historyQ: ReturnType<typeof useBacktestHistory>["historyQ"];
  historyItems: BacktestRunRow[];
  histCursor: string | null;
  loadMoreRuns: () => Promise<void>;
  selected: string | null;
  setSelected: (id: string | null) => void;
  compare: string[];
  setCompare: React.Dispatch<React.SetStateAction<string[]>>;
  noStrategies: boolean;
  deleteM: ReturnType<typeof useDeleteRun>;
  onClone: (r: BacktestRunRow) => Promise<void>;
}) {
  return (
    <HCell span={8}>
      <div className="panel">
        <div className="panel-head">
          <span>RUN HISTORY</span>
          <span className="muted mono fs-micro">select 2–6 to compare</span>
        </div>
        <div className="panel-body stack u-ov-auto">
          <HistoryFilterBar histFilter={histFilter} setHistFilter={setHistFilter} strategies={strategies} />
          <DataTable
            query={historyQ}
            showLoading
            items={historyQ.data ? historyItems : undefined}
            emptyText="No runs match the filters."
            headers={["", "RUN", "STRATEGY", "TF", "RANGE", "STATUS", "RETURN", ""]}
            renderRow={(r) => (
              <HistoryRow
                key={r.run_id}
                r={r}
                selected={selected === r.run_id}
                checked={compare.includes(r.run_id)}
                noStrategies={noStrategies}
                onToggleCompare={(on) => setCompare((c) => (on ? [...c, r.run_id].slice(-6) : c.filter((x) => x !== r.run_id)))}
                onOpen={() => setSelected(r.run_id)}
                onDelete={() => deleteM.mutate(r.run_id)}
                onClone={() => void onClone(r)}
                deleteBusy={deleteM.isPending}
              />
            )}
          />
          {histCursor && (
            <button type="button" className="btn btn-xs" onClick={() => void loadMoreRuns()}>
              LOAD MORE RUNS
            </button>
          )}
          <ComparePanel ids={compare} />
        </div>
      </div>
    </HCell>
  );
}

function applyClonedParams(
  c: BacktestDetail["config"],
  f: ReturnType<typeof useRunFormState>,
  schemaDefaults: Record<string, unknown> | undefined,
  pendingParams: React.MutableRefObject<{ strategyId: string; params: Record<string, unknown> } | null>,
  presetApplied: React.MutableRefObject<boolean>,
) {
  const cloned = c.params ?? {};
  const sid = strOr(c.strategy_id);
  if (schemaDefaults && sid === f.strategyId) {
    f.setParams(resolveParams(schemaDefaults, undefined, cloned));
    presetApplied.current = true;
    return;
  }
  pendingParams.current = { strategyId: sid, params: { ...cloned } };
}

function useCloneBacktestIntoForm(
  f: ReturnType<typeof useRunFormState>,
  schemaDefaults: Record<string, unknown> | undefined,
  pendingParams: React.MutableRefObject<{ strategyId: string; params: Record<string, unknown> } | null>,
  presetApplied: React.MutableRefObject<boolean>,
  setOosSplit: (v: string) => void,
  setBenchmark: (v: string) => void,
  setRisk: (v: Record<string, string>) => void,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  return async (row: BacktestRunRow) => {
    try {
      const d: BacktestDetail = await v1.backtest(row.run_id);
      applyBacktestConfig(d.config, f, setOosSplit, setBenchmark, setRisk);
      applyClonedParams(d.config, f, schemaDefaults, pendingParams, presetApplied);
      showToast(`Loaded ${row.run_id} into the form — change parameters and run`, "ok");
    } catch (e) {
      showToast(formatError(e), "err");
    }
  };
}

/** M30.3: a library gate run opened in F4 — its selected parameters as a normal backtest (counted as a trial). */
function useLabDraft(
  f: ReturnType<typeof useRunFormState>,
  schemaDefaults: Record<string, unknown> | undefined,
  pendingParams: React.MutableRefObject<{ strategyId: string; params: Record<string, unknown> } | null>,
  presetApplied: React.MutableRefObject<boolean>,
  set: {
    setOosSplit: (v: string) => void;
    setBenchmark: (v: string) => void;
    setRisk: (v: Record<string, string>) => void;
    setSymbolMode: (v: "typed" | "universe") => void;
  },
) {
  const draft = useTerminalStore((s) => s.labDraft);
  const setLabDraft = useTerminalStore((s) => s.setLabDraft);
  const showToast = useTerminalStore((s) => s.showToast);
  useEffect(() => {
    if (!draft) return;
    const c = draft.config as BacktestDetail["config"];
    applyBacktestConfig(c, f, set.setOosSplit, set.setBenchmark, set.setRisk);
    applyClonedParams(c, f, schemaDefaults, pendingParams, presetApplied);
    set.setSymbolMode(c.universe && (c.universe as { name?: string }).name ? "universe" : "typed");
    setLabDraft(null);
    showToast(`Loaded ${draft.label} into the form — a run here counts as a trial of its prereg`, "ok");
    // the draft is consumed once; the form setters are stable
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft]);
}

function useApplyDefaultSettings(
  defaults: { default_capital: string; default_slippage_bps: number } | undefined,
  setCapital: (v: string) => void,
  setSlippage: (v: string) => void,
) {
  useEffect(() => {
    if (!defaults) return;
    setCapital(defaults.default_capital);
    setSlippage(String(defaults.default_slippage_bps));
  }, [defaults, setCapital, setSlippage]);
}

function useBacktestRunActions(
  f: ReturnType<typeof useRunFormState>,
  risk: Record<string, string>,
  symbolMode: "typed" | "universe",
  oosSplit: string,
  benchmark: string,
  setSelected: (id: string | null) => void,
) {
  const formError = baseBacktestError(f, symbolMode, oosSplit) ?? numericBacktestError(f);
  const body = formError ? null : buildBacktestBody(f, risk, symbolMode, oosSplit, benchmark);
  const trial = useTrialPreview("backtest", body);
  const runM = useQueueRun(
    () => v1.runBacktest(buildBacktestBody(f, risk, symbolMode, oosSplit, benchmark)),
    (r) => `Queued ${r.run_id} (position ${r.queue_position})${r.holdout_read ? " — read the hold-out window" : ""}`,
    [["v1", "research"], ["v1", "backtests"], ["v1", "jobs"]],
    setSelected,
  );
  return { formError, trial, runM };
}

function BacktestSelectedResult({ runId }: { runId: string | null }) {
  return <ResultsCell show={Boolean(runId)}>{runId && <BacktestResults runId={runId} />}</ResultsCell>;
}

function useBacktestCatalogAndPresets(f: ReturnType<typeof useRunFormState>) {
  const catalog = useStrategyCatalog(f.strategyId, f.setStrategyId);
  useApplyDefaultSettings(catalog.settingsQ.data?.defaults, f.setCapital, f.setSlippage);
  const { pendingParams, presetApplied } = useBacktestPresetSync(
    f.strategyId,
    catalog.schemaQ.data?.defaults,
    catalog.presetsQ.data?.items,
    f.setParams,
  );
  return { ...catalog, pendingParams, presetApplied };
}

function initialStrategyFromUrl() {
  return new URLSearchParams(window.location.search).get("strategy") ?? "";
}

export function BacktestLabView() {
  const f = useRunFormState(initialStrategyFromUrl());
  const [oosSplit, setOosSplit] = useState("");
  const [benchmark, setBenchmark] = useState("");
  const [risk, setRisk] = useState<Record<string, string>>({});
  const [symbolMode, setSymbolMode] = useState<"typed" | "universe">("typed");
  const [histFilter, setHistFilter] = useState<HistFilter>({ strategy: "", status: "", from: "", to: "" });
  const [selected, setSelected] = useState<string | null>(null);
  const [compare, setCompare] = useState<string[]>([]);

  const { strategiesQ, strategies, noStrategies, schemaQ, presetsQ, pendingParams, presetApplied } = useBacktestCatalogAndPresets(f);
  const { historyQ, historyItems, histCursor, loadMoreRuns } = useBacktestHistory(histFilter);
  const { formError, trial, runM } = useBacktestRunActions(f, risk, symbolMode, oosSplit, benchmark, setSelected);
  const deleteM = useDeleteRun((id) => v1.deleteBacktest(id), ["v1", "backtests"], selected, setSelected, (id) => setCompare((c) => c.filter((x) => x !== id)));
  const loadIntoForm = useCloneBacktestIntoForm(f, schemaQ.data?.defaults, pendingParams, presetApplied, setOosSplit, setBenchmark, setRisk);
  useLabDraft(f, schemaQ.data?.defaults, pendingParams, presetApplied, { setOosSplit, setBenchmark, setRisk, setSymbolMode });

  return (
    <HGrid>
      <SetupPanel
        title="BACKTEST LAB — SETUP"
        shortcut="F4"
        strategiesQ={strategiesQ}
        strategies={strategies}
        strategyId={f.strategyId}
        onStrategyId={f.setStrategyId}
        noStrategies={noStrategies}
        emptyMessage="NO STRATEGIES REGISTERED — strategies are plugins (docs/guides/strategy-plugins.md); the form is enabled as soon as one is registered. Past runs below remain viewable."
        submitLabel="RUN BACKTEST"
        runM={runM}
        trial={trial}
        formError={formError}
        gridChildren={
          <>
            <PresetSelect presets={presetsQ.data?.items} defaults={schemaQ.data?.defaults} onApply={f.setParams} />
            <SymbolSourceFields f={f} symbolMode={symbolMode} setSymbolMode={setSymbolMode} benchmark={benchmark} setBenchmark={setBenchmark} oosSplit={oosSplit} setOosSplit={setOosSplit} />
          </>
        }
      >
        <RiskLimitsFields title="RISK LIMITS (blank = not enforced; every order is still routed through the risk gate)" risk={risk} onChange={setRisk} />
        <ExecutionModelFields sizing={f.sizing} onSizing={f.setSizing} fill={f.fill} onFill={f.setFill} universe={f.universe} onUniverse={f.setUniverse} adjustVolume={f.adjustVolume} onAdjustVolume={f.setAdjustVolume} fno={f.fno} onFno={f.setFno} />
        <StrategySchemaSection title="STRATEGY PARAMETERS (from schema)" schemaQ={schemaQ} params={f.params} onChange={f.setParams} />
      </SetupPanel>
      <QueueCell maxHeight={180} />
      <RunHistoryPanel
        histFilter={histFilter} setHistFilter={setHistFilter} strategies={strategies}
        historyQ={historyQ} historyItems={historyItems} histCursor={histCursor} loadMoreRuns={loadMoreRuns}
        selected={selected} setSelected={setSelected} compare={compare} setCompare={setCompare}
        noStrategies={noStrategies} deleteM={deleteM} onClone={loadIntoForm}
      />
      <BacktestSelectedResult runId={selected} />
    </HGrid>
  );
}
