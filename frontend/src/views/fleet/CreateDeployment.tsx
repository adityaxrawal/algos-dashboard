import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type InstrumentV1 } from "../../api/v1";
import { useTerminalStore } from "../../store/terminalStore";
import { depKeys } from "../../hooks/depKeys";
import {
  FormSubmitBar,
  PresetSelect,
  RiskLimitsFields,
  StrategyFieldset,
  StrategySchemaSection,
  StrategySelect,
  useStrategyCatalog,
} from "../shared/StrategyFormParts";
import { FnoFields } from "../FnoFields";
import { DEFAULT_FNO, type FnoForm } from "../fnoTypes";
import { SizingFields } from "../SizingFields";
import { DEFAULT_SIZING, type SizingForm } from "../sizingTypes";
import { DeploymentInstrumentChips } from "./DeploymentInstrumentChips";
import { buildDeploymentBody, deploymentFormError, timeframeChoice } from "./createDeploymentForm";

function applySchemaDefaults(
  defaults: Record<string, unknown>,
  deployDraft: ReturnType<typeof useTerminalStore.getState>["deployDraft"],
  strategyId: string,
) {
  const isDraftMatch = Boolean(deployDraft && deployDraft.strategy_id === strategyId);
  return isDraftMatch && deployDraft ? { ...defaults, ...deployDraft.params } : { ...defaults };
}

function useDeploymentDraftSync(
  defaults: { default_capital: string } | undefined,
  schemaDefaults: Record<string, unknown> | undefined,
  strategyId: string,
  setStrategyId: (v: string) => void,
  setCapital: (v: string) => void,
  setParams: (v: Record<string, unknown>) => void,
  setSourceRunId: (v: string | undefined) => void,
  setConfigHash: (v: string | undefined) => void,
) {
  const deployDraft = useTerminalStore((s) => s.deployDraft);
  useEffect(() => {
    if (defaults) setCapital(defaults.default_capital);
  }, [defaults, setCapital]);

  useEffect(() => {
    if (!deployDraft) return;
    setStrategyId(deployDraft.strategy_id);
    setParams({ ...deployDraft.params });
    setSourceRunId(deployDraft.source_run_id);
    setConfigHash(deployDraft.config_hash);
  }, [deployDraft, setStrategyId, setParams, setSourceRunId, setConfigHash]);

  useEffect(() => {
    if (!schemaDefaults) return;
    setParams(applySchemaDefaults(schemaDefaults, deployDraft, strategyId));
  }, [schemaDefaults, deployDraft, strategyId, setParams]);
}

function initialDraftValues(deployDraft: ReturnType<typeof useTerminalStore.getState>["deployDraft"]) {
  if (!deployDraft) {
    return { strategyId: "", params: {}, sourceRunId: undefined, configHash: undefined };
  }
  return {
    strategyId: deployDraft.strategy_id,
    params: deployDraft.params,
    sourceRunId: deployDraft.source_run_id,
    configHash: deployDraft.config_hash,
  };
}

function useDeploymentExecutionState() {
  const [mode, setMode] = useState<"paper" | "live">("paper");
  const [capital, setCapital] = useState("1000000");
  const [session, setSession] = useState<Record<string, string>>({});
  const [risk, setRisk] = useState<Record<string, string>>({});
  const [sizing, setSizing] = useState<SizingForm>(DEFAULT_SIZING);
  const [fno, setFno] = useState<FnoForm>(DEFAULT_FNO);
  const [allowOvernight, setAllowOvernight] = useState(false);
  const [timeframe, setTimeframe] = useState("");
  const [picked, setPicked] = useState<InstrumentV1[]>([]);
  const [universeName, setUniverseName] = useState("");
  const [q, setQ] = useState("");
  return {
    mode, setMode, capital, setCapital, session, setSession, risk, setRisk,
    sizing, setSizing, fno, setFno, allowOvernight, setAllowOvernight, timeframe, setTimeframe,
    picked, setPicked, universeName, setUniverseName, q, setQ,
  };
}

function useCreateDeploymentForm() {
  const init = initialDraftValues(useTerminalStore((s) => s.deployDraft));
  const [strategyId, setStrategyId] = useState(init.strategyId);
  const catalog = useStrategyCatalog(strategyId, setStrategyId);
  const [params, setParams] = useState<Record<string, unknown>>(init.params);
  const [sourceRunId, setSourceRunId] = useState<string | undefined>(init.sourceRunId);
  const [configHash, setConfigHash] = useState<string | undefined>(init.configHash);
  const exec = useDeploymentExecutionState();

  useDeploymentDraftSync(
    catalog.settingsQ.data?.defaults,
    catalog.schemaQ.data?.defaults,
    strategyId, setStrategyId, exec.setCapital, setParams, setSourceRunId, setConfigHash,
  );

  return { catalog, strategyId, setStrategyId, params, setParams, sourceRunId, configHash, ...exec };
}

function SessionOverridesFields({
  session,
  setSession,
  defaults,
}: {
  session: Record<string, string>;
  setSession: (v: Record<string, string>) => void;
  defaults: { entry_start?: string; entry_end?: string; square_off?: string } | undefined;
}) {
  const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;
  return (
    <div className="mt-3">
      {lbl("SESSION OVERRIDES HH:MM (blank = platform defaults from F8)")}
      <div className="config-form-grid">
        {(["entry_start", "entry_end", "square_off"] as const).map((k) => (
          <label key={k} className="u-d-flex u-fd-column u-gap-3px">{lbl(k.toUpperCase().replace("_", " "))}
            <input
              className="input"
              placeholder={defaults?.[k] ?? "HH:MM"}
              value={session[k] ?? ""}
              onChange={(e) => setSession({ ...session, [k]: e.target.value })}
            />
          </label>
        ))}
      </div>
    </div>
  );
}

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

function DraftSourceBanner({ sourceRunId, configHash }: { sourceRunId?: string; configHash?: string }) {
  if (!sourceRunId) return null;
  const cfgTag = configHash ? ` (cfg ${configHash.slice(0, 10)})` : "";
  return (
    <div className="mono fs-chrome pos">
      Pre-filled from backtest {sourceRunId}{cfgTag}.
    </div>
  );
}

function FnoLiveNote({ enabled }: { enabled: boolean }) {
  if (!enabled) return null;
  return (
    <div className="mono muted u-fs-micro u-mt-4px">
      Live/paper F&amp;O: contracts come from the cached Dhan NSE_FNO master (sync instruments in F3) — the nearest <b>expiry code</b> expiries and
      <b> offsets</b> strikes either side of at-the-money are loaded and follow spot. Add each underlying to the instruments above for its price.
      Short options need <b>allow shorts</b>; paper reserves margin as the % of the underlying you set, live asks Dhan&apos;s margin calculator.
    </div>
  );
}

function LiveModeNotice({ mode }: { mode: "paper" | "live" }) {
  if (mode !== "live") return null;
  return (
    <div className="mono neg u-mt-8px u-fs-chrome">
      LIVE: the deployment is only created here. Starting it requires an all-green pre-flight, a typed confirmation and the promotion gate (F2).
    </div>
  );
}

function DeploymentBaseGrid({
  s,
  universes,
}: {
  s: ReturnType<typeof useCreateDeploymentForm>;
  universes: { name: string; n_symbols: number }[] | undefined;
}) {
  const { strategies, schemaQ, presetsQ } = s.catalog;
  const tf = timeframeChoice(strategies?.find((x) => x.strategy_id === s.strategyId)?.timeframes, s.timeframe);
  return (
    <div className="config-form-grid">
      <StrategySelect strategies={strategies} value={s.strategyId} onChange={s.setStrategyId} />
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("TIMEFRAME")}
        <select className="select" data-testid="deploy-timeframe" value={tf.value} onChange={(e) => s.setTimeframe(e.target.value)}>
          {tf.options.map((o) => <option key={o} value={o}>{o === "daily" ? "DAILY (one decision a day)" : `${o} bars`}</option>)}
        </select>
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MODE")}
        <select className="select" value={s.mode} onChange={(e) => s.setMode(e.target.value as "paper" | "live")}>
          <option value="paper">PAPER (simulated fills)</option>
          <option value="live">LIVE (real money)</option>
        </select>
      </label>
      <PresetSelect presets={presetsQ.data?.items} defaults={schemaQ.data?.defaults} onApply={s.setParams} />
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("CAPITAL ₹")}
        <input className="input" inputMode="decimal" value={s.capital} onChange={(e) => s.setCapital(e.target.value)} />
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px u-gc-span-2">{lbl("INSTRUMENTS (search ≥ 2 chars)")}
        <input className="input" value={s.q} placeholder="RELIANCE" onChange={(e) => s.setQ(e.target.value)} />
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("OR UNIVERSE (today's members)")}
        <select className="select" value={s.universeName} onChange={(e) => s.setUniverseName(e.target.value)}>
          <option value="">— pick instruments above —</option>
          {(universes ?? []).map((u) => <option key={u.name} value={u.name}>{u.name} ({u.n_symbols})</option>)}
        </select>
      </label>
    </div>
  );
}

function useCreateDeploymentMutation(s: ReturnType<typeof useCreateDeploymentForm>, onCreated: (id: string) => void) {
  const showToast = useTerminalStore((st) => st.showToast);
  const setDeployDraft = useTerminalStore((st) => st.setDeployDraft);
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      v1.createDeployment(
        buildDeploymentBody({
          strategyId: s.strategyId, mode: s.mode, params: s.params, picked: s.picked,
          universeName: s.universeName, capital: s.capital, risk: s.risk, sizing: s.sizing,
          fno: s.fno, allowOvernight: s.allowOvernight, session: s.session,
          sourceRunId: s.sourceRunId,
          timeframe: timeframeChoice(s.catalog.strategies?.find((x) => x.strategy_id === s.strategyId)?.timeframes, s.timeframe).value,
        }),
      ),
    onSuccess: (d) => {
      showToast(`Created ${d.deployment_id}`, "ok");
      setDeployDraft(null);
      void qc.invalidateQueries({ queryKey: depKeys.list });
      onCreated(d.deployment_id);
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
}

/** DEP-01 form: strategy (STR-01) + params (STR-03 schema) + instruments (INS-01) + capital + risk. */
export function CreateDeployment({ onCreated }: { onCreated: (id: string) => void }) {
  const s = useCreateDeploymentForm();
  const { strategiesQ, noStrategies, schemaQ, settingsQ } = s.catalog;
  const universesQ = useQuery({ queryKey: ["v1", "universes"], queryFn: v1.universes });
  const searchQ = useQuery({
    queryKey: ["v1", "instrument-search", s.q],
    queryFn: () => v1.instruments({ q: s.q, limit: 8 }),
    enabled: s.q.trim().length >= 2,
  });
  const formError = deploymentFormError({
    strategyId: s.strategyId, picked: s.picked, universeName: s.universeName,
    capital: s.capital, sizing: s.sizing, fno: s.fno,
  });
  const createM = useCreateDeploymentMutation(s, onCreated);

  return (
    <div className="panel">
      <div className="panel-head"><span>NEW DEPLOYMENT</span></div>
      <div className="panel-body stack">
        <DraftSourceBanner sourceRunId={s.sourceRunId} configHash={s.configHash} />
        <StrategyFieldset
          strategiesQ={strategiesQ}
          noStrategies={noStrategies}
          showLoading={false}
          emptyMessage="NO STRATEGIES REGISTERED — deployments need a strategy plugin (docs/guides/strategy-plugins.md)."
        >
          <DeploymentBaseGrid s={s} universes={universesQ.data?.items} />
          <DeploymentInstrumentChips
            searchHits={searchQ.data?.items}
            picked={s.picked}
            onAdd={(it) => s.setPicked((p) => [...p, it])}
            onRemove={(id) => s.setPicked((x) => x.filter((i) => i.instrument_id !== id))}
          />
          <RiskLimitsFields
            title="RISK LIMITS FOR THIS DEPLOYMENT (blank = default; the tighter of these and the global limits applies)"
            risk={s.risk}
            onChange={s.setRisk}
          />
          <div className="mt-3"><SizingFields value={s.sizing} onChange={s.setSizing} /></div>
          <div className="mt-3">
            <label className="mono row">
              <input type="checkbox" data-testid="allow-overnight" checked={s.allowOvernight} onChange={(e) => s.setAllowOvernight(e.target.checked)} />
              ALLOW OVERNIGHT POSITIONS (CNC / MARGIN product held past square-off; off = everything flattens intraday)
            </label>
          </div>
          <div className="mt-3" data-testid="deploy-fno">
            <FnoFields value={s.fno} onChange={s.setFno} live />
            <FnoLiveNote enabled={s.fno.enabled} />
          </div>
          <SessionOverridesFields session={s.session} setSession={s.setSession} defaults={settingsQ.data?.defaults.session} />
          <LiveModeNotice mode={s.mode} />
          <StrategySchemaSection title="STRATEGY PARAMETERS (from schema)" schemaQ={schemaQ} params={s.params} onChange={s.setParams} />
          <FormSubmitBar
            label={s.mode === "live" ? "CREATE (LIVE)" : "CREATE (PAPER)"}
            pendingLabel="CREATING…"
            pending={createM.isPending}
            disabled={Boolean(formError)}
            formError={formError}
            onSubmit={() => createM.mutate()}
          />
        </StrategyFieldset>
      </div>
    </div>
  );
}
