import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { TIMEFRAMES, v1, type BacktestBody, type JsonSchemaProp } from "../../api/v1";
import { JobsPanel } from "../../components/terminal/JobsPanel";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { HCell } from "../../components/ui";
import { Loading } from "../../components/ui/States";
import { useTerminalStore } from "../../store/terminalStore";
import { ResearchNotice } from "../backtest/ResearchNotice";
import { usePreregBinding, useTrialPreview } from "../../hooks/useResearchPreview";
import { holdoutMax } from "../../utils/researchNotice";
import { SchemaForm } from "../backtest/SchemaForm";
import { FillModelFields } from "../FillModelFields";
import { FnoFields } from "../FnoFields";
import { SizingFields } from "../SizingFields";
import { UniverseFields } from "../UniverseFields";
import { DEFAULT_FILL, toFillPayload, type FillForm } from "../fillModel";
import { toFnoPayload } from "../fno";
import { DEFAULT_FNO, type FnoForm } from "../fnoTypes";
import { RISK_FIELDS } from "../riskFields";
import { toPayload } from "../sizing";
import { DEFAULT_SIZING, type SizingForm } from "../sizingTypes";
import { toUniversePayload } from "../universe";
import { DEFAULT_UNIVERSE, type UniverseForm } from "../universeTypes";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

/** Shared strategy list + schema + presets + settings queries with auto-selection of the first strategy. */
export function useStrategyCatalog(strategyId: string, setStrategyId: (id: string) => void) {
  const strategiesQ = useQuery({ queryKey: ["v1", "strategies"], queryFn: v1.strategies });
  const strategies = useMemo(() => strategiesQ.data?.items ?? [], [strategiesQ.data?.items]);

  useEffect(() => {
    if (!strategyId && strategies.length) setStrategyId(strategies[0].strategy_id);
  }, [strategies, strategyId, setStrategyId]);

  const schemaQ = useQuery({
    queryKey: ["v1", "strategy-schema", strategyId],
    queryFn: () => v1.strategySchema(strategyId),
    enabled: Boolean(strategyId),
  });
  const presetsQ = useQuery({
    queryKey: ["v1", "presets", strategyId],
    queryFn: () => v1.presets(strategyId),
    enabled: Boolean(strategyId),
  });
  const settingsQ = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });

  return {
    strategiesQ,
    strategies,
    noStrategies: strategiesQ.isSuccess && strategies.length === 0,
    schemaQ,
    presetsQ,
    settingsQ,
  };
}

export function StrategySelect({
  strategies,
  value,
  onChange,
}: {
  strategies: { strategy_id: string; name: string; version: string }[];
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <label className="u-d-flex u-fd-column u-gap-3px">
      {lbl("STRATEGY")}
      <select className="select" value={value} onChange={(e) => onChange(e.target.value)}>
        {strategies.map((s) => (
          <option key={s.strategy_id} value={s.strategy_id}>
            {s.name} v{s.version}
          </option>
        ))}
      </select>
    </label>
  );
}

export function PresetSelect({
  presets,
  defaults,
  onApply,
}: {
  presets: { preset_id: string; name: string; params: Record<string, unknown> }[] | undefined;
  defaults: Record<string, unknown> | undefined;
  onApply: (next: Record<string, unknown>) => void;
}) {
  return (
    <label className="u-d-flex u-fd-column u-gap-3px">
      {lbl("PRESET")}
      <select
        className="select"
        value=""
        onChange={(e) => {
          const pr = presets?.find((x) => x.preset_id === e.target.value);
          if (pr) onApply({ ...(defaults ?? {}), ...pr.params });
        }}
      >
        <option value="">— load a saved preset —</option>
        {presets?.map((x) => (
          <option key={x.preset_id} value={x.preset_id}>
            {x.name}
          </option>
        ))}
      </select>
    </label>
  );
}

export function RunDateTimeframeFields({
  timeframe,
  onTimeframe,
  from,
  onFrom,
  to,
  onTo,
  toMax,
  toTitle,
}: {
  timeframe: string;
  onTimeframe: (v: string) => void;
  from: string;
  onFrom: (v: string) => void;
  to: string;
  onTo: (v: string) => void;
  toMax?: string;
  toTitle?: string;
}) {
  return (
    <>
      <label className="u-d-flex u-fd-column u-gap-3px">
        {lbl("TIMEFRAME")}
        <select className="select" value={timeframe} onChange={(e) => onTimeframe(e.target.value)}>
          {TIMEFRAMES.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">
        {lbl("FROM")}
        <input className="input" type="date" value={from} onChange={(e) => onFrom(e.target.value)} />
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">
        {lbl("TO")}
        <input className="input" type="date" value={to} max={toMax} title={toTitle} onChange={(e) => onTo(e.target.value)} />
      </label>
    </>
  );
}

export function RunCapitalCostFields({
  capitalLabel = "INITIAL CAPITAL ₹",
  capital,
  onCapital,
  slippage,
  onSlippage,
  overnight,
  onOvernight,
  squareoff,
  onSquareoff,
}: {
  capitalLabel?: string;
  capital: string;
  onCapital: (v: string) => void;
  slippage: string;
  onSlippage: (v: string) => void;
  overnight: boolean;
  onOvernight: (v: boolean) => void;
  squareoff: boolean;
  onSquareoff: (v: boolean) => void;
}) {
  return (
    <>
      <label className="u-d-flex u-fd-column u-gap-3px">
        {lbl(capitalLabel)}
        <input className="input" inputMode="decimal" value={capital} onChange={(e) => onCapital(e.target.value)} />
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">
        {lbl("SLIPPAGE (bps)")}
        <input className="input" inputMode="decimal" value={slippage} onChange={(e) => onSlippage(e.target.value)} />
      </label>
      <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
        <input type="checkbox" checked={overnight} onChange={(e) => onOvernight(e.target.checked)} />
        {lbl("ALLOW OVERNIGHT")}
      </label>
      <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
        <input type="checkbox" checked={squareoff} onChange={(e) => onSquareoff(e.target.checked)} />
        {lbl("FORCE INTRADAY SQUARE-OFF")}
      </label>
    </>
  );
}

export function RiskLimitsFields({
  title,
  risk,
  onChange,
  fields = RISK_FIELDS,
}: {
  title: string;
  risk: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
  fields?: { key: string; label: string }[];
}) {
  return (
    <div className="mt-3">
      {lbl(title)}
      <div className="config-form-grid">
        {fields.map((f) => (
          <label key={f.key} className="u-d-flex u-fd-column u-gap-3px">
            {lbl(f.label)}
            <input
              className="input"
              type="number"
              min={0}
              value={risk[f.key] ?? ""}
              onChange={(e) => onChange({ ...risk, [f.key]: e.target.value })}
            />
          </label>
        ))}
      </div>
    </div>
  );
}

export function StrategySchemaSection({
  title,
  schemaQ,
  params,
  onChange,
}: {
  title: string;
  schemaQ: {
    isError: boolean;
    error: unknown;
    refetch: () => Promise<unknown>;
    data?: { schema: { properties?: Record<string, JsonSchemaProp> } };
  };
  params: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
}) {
  return (
    <div className="mt-3">
      {lbl(title)}
      {schemaQ.isError && <ErrorCard err={schemaQ.error} onRetry={() => void schemaQ.refetch()} />}
      {schemaQ.data && <SchemaForm properties={schemaQ.data.schema.properties ?? {}} value={params} onChange={onChange} />}
    </div>
  );
}

export function KpiTile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="kpi-box">
      <div className="kpi-label">{label}</div>
      <div className="kpi-val">{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

export function ExecutionModelFields({
  sizing,
  onSizing,
  fill,
  onFill,
  universe,
  onUniverse,
  adjustVolume,
  onAdjustVolume,
  fno,
  onFno,
}: {
  sizing: SizingForm;
  onSizing: (v: SizingForm) => void;
  fill: FillForm;
  onFill: (v: FillForm) => void;
  universe: UniverseForm;
  onUniverse: (v: UniverseForm) => void;
  adjustVolume: boolean;
  onAdjustVolume: (v: boolean) => void;
  fno: FnoForm;
  onFno: (v: FnoForm) => void;
}) {
  return (
    <>
      <div className="mt-3"><SizingFields value={sizing} onChange={onSizing} /></div>
      <div className="mt-3"><FillModelFields value={fill} onChange={onFill} /></div>
      <div className="mt-3"><UniverseFields value={universe} onChange={onUniverse} adjustVolume={adjustVolume} onAdjustVolume={onAdjustVolume} /></div>
      <div className="mt-3"><FnoFields value={fno} onChange={onFno} /></div>
    </>
  );
}

export function QueueCell({ maxHeight }: { maxHeight: number }) {
  return (
    <HCell span={4}>
      <div className="panel">
        <div className="panel-head"><span>QUEUE</span></div>
        <JobsPanel maxHeight={maxHeight} />
      </div>
    </HCell>
  );
}

export function ResultsCell({ show, children }: { show: boolean; children: ReactNode }) {
  return (
    <HCell span={12}>
      {show && (
        <div className="panel">
          <div className="panel-head"><span>RESULTS</span></div>
          <div className="panel-body">{children}</div>
        </div>
      )}
    </HCell>
  );
}

export function FormSubmitBar({
  label,
  pendingLabel,
  pending,
  disabled,
  formError,
  onSubmit,
}: {
  label: string;
  pendingLabel: string;
  pending: boolean;
  disabled: boolean;
  formError: string | null;
  onSubmit: () => void;
}) {
  return (
    <div className="u-mt-10px u-d-flex u-gap-10px u-ai-center">
      <button className="btn btn-amber" disabled={disabled || pending} onClick={onSubmit}>
        {pending ? pendingLabel : label}
      </button>
      {formError && <span className="mono muted fs-chrome">{formError}</span>}
    </div>
  );
}

function RunSubmitBlock({
  label,
  pendingLabel,
  pending,
  disabled,
  formError,
  preview,
  onSubmit,
}: {
  label: string;
  pendingLabel: string;
  pending: boolean;
  disabled: boolean;
  formError: string | null;
  preview: Parameters<typeof ResearchNotice>[0]["preview"];
  onSubmit: () => void;
}) {
  return (
    <>
      <FormSubmitBar
        label={label}
        pendingLabel={pendingLabel}
        pending={pending}
        disabled={disabled}
        formError={formError}
        onSubmit={onSubmit}
      />
      <ResearchNotice preview={preview} />
    </>
  );
}

function StrategyFieldsetNotices({
  strategiesQ,
  noStrategies,
  emptyMessage,
  isLoading,
}: {
  strategiesQ: { isError: boolean; error: unknown; refetch: () => Promise<unknown> };
  noStrategies: boolean;
  emptyMessage: string;
  isLoading: boolean;
}) {
  return (
    <>
      {isLoading && <Loading />}
      {strategiesQ.isError && <ErrorCard err={strategiesQ.error} onRetry={() => void strategiesQ.refetch()} />}
      {noStrategies && <div className="mono muted fs-chrome">{emptyMessage}</div>}
    </>
  );
}

export function StrategyFieldset({
  strategiesQ,
  noStrategies,
  emptyMessage,
  showLoading = true,
  children,
}: {
  strategiesQ: { isPending: boolean; isError: boolean; error: unknown; refetch: () => Promise<unknown> };
  noStrategies: boolean;
  emptyMessage: string;
  showLoading?: boolean;
  children: ReactNode;
}) {
  return (
    <>
      <StrategyFieldsetNotices
        strategiesQ={strategiesQ}
        noStrategies={noStrategies}
        emptyMessage={emptyMessage}
        isLoading={showLoading && strategiesQ.isPending}
      />
      <fieldset disabled={noStrategies || strategiesQ.isPending} className="u-b-0 u-p-0 u-m-0">
        {children}
      </fieldset>
    </>
  );
}

function holdoutTitle(bindingData: ReturnType<typeof usePreregBinding>["data"]): string | undefined {
  if (!holdoutMax(bindingData)) return undefined;
  return `Locked from ${bindingData?.holdout_start} until ${bindingData?.prereg} passes §6.2`;
}

function useRunFormBase(initialStrategy: string) {
  const [strategyId, setStrategyId] = useState(initialStrategy);
  const [symbols, setSymbols] = useState("");
  const [timeframe, setTimeframe] = useState<string>("daily");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [capital, setCapital] = useState("1000000");
  const [slippage, setSlippage] = useState("5");
  const [overnight, setOvernight] = useState(false);
  const [squareoff, setSquareoff] = useState(false);
  return {
    strategyId, setStrategyId,
    symbols, setSymbols,
    timeframe, setTimeframe,
    from, setFrom,
    to, setTo,
    capital, setCapital,
    slippage, setSlippage,
    overnight, setOvernight,
    squareoff, setSquareoff,
  };
}

/** Shared form state for BacktestLabView and ResearchView run setups. */
export function useRunFormState(initialStrategy = "") {
  const base = useRunFormBase(initialStrategy);
  const [sizing, setSizing] = useState<SizingForm>(DEFAULT_SIZING);
  const [fill, setFill] = useState<FillForm>(DEFAULT_FILL);
  const [universe, setUniverse] = useState<UniverseForm>(DEFAULT_UNIVERSE);
  const [adjustVolume, setAdjustVolume] = useState(true);
  const [fno, setFno] = useState<FnoForm>(DEFAULT_FNO);
  const [params, setParams] = useState<Record<string, unknown>>({});

  const symbolList = useMemo(
    () => base.symbols.split(/[\s,]+/).map((s) => s.trim().toUpperCase()).filter(Boolean),
    [base.symbols],
  );

  const binding = usePreregBinding(base.strategyId);

  return {
    ...base,
    symbolList,
    sizing, setSizing,
    fill, setFill,
    universe, setUniverse,
    adjustVolume, setAdjustVolume,
    fno, setFno,
    params, setParams,
    binding,
    toMax: holdoutMax(binding.data),
    toTitle: holdoutTitle(binding.data),
  };
}

export function buildBaseBacktestBody(
  f: ReturnType<typeof useRunFormState>,
  overrides: {
    symbols: BacktestBody["symbols"];
    risk?: Record<string, number>;
    oos_split_date?: string | null;
    benchmark?: string | null;
  },
): BacktestBody {
  return {
    strategy_id: f.strategyId,
    symbols: overrides.symbols,
    timeframe: f.timeframe,
    from: f.from,
    to: f.to,
    initial_capital: f.capital,
    slippage_bps: Number(f.slippage),
    params: f.params,
    allow_overnight: f.overnight,
    force_intraday_squareoff: f.squareoff,
    risk: overrides.risk ?? {},
    sizing: toPayload(f.sizing),
    fill_model: toFillPayload(f.fill),
    universe: toUniversePayload(f.universe),
    adjust_volume: f.adjustVolume,
    fno: toFnoPayload(f.fno),
    ...(overrides.oos_split_date !== undefined ? { oos_split_date: overrides.oos_split_date } : {}),
    ...(overrides.benchmark !== undefined ? { benchmark: overrides.benchmark } : {}),
  };
}

export function useQueueRun<TResp extends { run_id: string; holdout_read?: boolean }>(
  runFn: () => Promise<TResp>,
  formatSuccess: (r: TResp) => string,
  invalidateKeys: readonly (readonly string[])[],
  setSelected: (id: string) => void,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  return useMutation({
    mutationFn: runFn,
    onSuccess: (r) => {
      showToast(formatSuccess(r), "ok");
      setSelected(r.run_id);
      for (const queryKey of invalidateKeys) void qc.invalidateQueries({ queryKey: [...queryKey] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
}

export function SetupPanel({
  title,
  shortcut,
  strategiesQ,
  strategies,
  strategyId,
  onStrategyId,
  noStrategies,
  emptyMessage,
  submitLabel,
  runM,
  trial,
  formError,
  gridChildren,
  children,
}: {
  title: string;
  shortcut: string;
  strategiesQ: { isPending: boolean; isError: boolean; error: unknown; refetch: () => Promise<unknown> };
  strategies: { strategy_id: string; name: string; version: string }[];
  strategyId: string;
  onStrategyId: (id: string) => void;
  noStrategies: boolean;
  emptyMessage: string;
  submitLabel: string;
  runM: { isPending: boolean; mutate: () => void };
  trial: { data?: Parameters<typeof ResearchNotice>[0]["preview"] };
  formError: string | null;
  gridChildren: ReactNode;
  children: ReactNode;
}) {
  return (
    <HCell span={12}>
      <div className="panel">
        <div className="panel-head"><span>{title}</span><span className="muted">{shortcut}</span></div>
        <div className="panel-body stack">
          <StrategyFieldset strategiesQ={strategiesQ} noStrategies={noStrategies} emptyMessage={emptyMessage}>
            <div className="config-form-grid">
              <StrategySelect strategies={strategies} value={strategyId} onChange={onStrategyId} />
              {gridChildren}
            </div>
            {children}
            <RunSubmitBlock
              label={submitLabel}
              pendingLabel="QUEUEING…"
              pending={runM.isPending}
              disabled={Boolean(formError) || trial.data?.locked === true}
              formError={formError}
              preview={trial.data}
              onSubmit={() => runM.mutate()}
            />
          </StrategyFieldset>
        </div>
      </div>
    </HCell>
  );
}

export function useDeleteRun(
  deleteFn: (id: string) => Promise<unknown>,
  invalidateKey: readonly string[],
  selected: string | null,
  setSelected: (id: string | null) => void,
  onAfter?: (id: string) => void,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  return useMutation({
    mutationFn: deleteFn,
    onSuccess: (_r, id) => {
      showToast(`Deleted ${id}`, "ok");
      if (selected === id) setSelected(null);
      onAfter?.(id);
      void qc.invalidateQueries({ queryKey: [...invalidateKey] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
}

export function RunHistoryActions({
  onOpen,
  onDelete,
  deleteBusy,
  confirmText,
  extra,
}: {
  onOpen: () => void;
  onDelete: () => void;
  deleteBusy: boolean;
  confirmText: string;
  extra?: ReactNode;
}) {
  return (
    <td className="u-ws-nowrap">
      <button className="btn btn-xs" onClick={onOpen}>OPEN</button>{" "}
      {extra}
      <button
        className="btn btn-xs btn-neg"
        disabled={deleteBusy}
        onClick={() => { if (window.confirm(confirmText)) onDelete(); }}
      >
        DEL
      </button>
    </td>
  );
}

export { useTrialPreview };
