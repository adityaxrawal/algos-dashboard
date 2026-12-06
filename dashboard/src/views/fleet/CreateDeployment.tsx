import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1, type InstrumentV1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";
import { depKeys } from "../../hooks/useDeploymentStream";
import { SchemaForm } from "../backtest/SchemaForm";
import { RISK_FIELDS } from "../riskFields";
import { FnoFields } from "../FnoFields";
import { DEFAULT_FNO, fnoDeployError, toFnoPayload, type FnoForm } from "../fno";
import { SizingFields } from "../SizingFields";
import { DEFAULT_SIZING, sizingError, toPayload, type SizingForm } from "../sizing";

/** DEP-01 form: strategy (STR-01) + params (STR-03 schema) + instruments (INS-01) + capital + risk. */
export function CreateDeployment({ onCreated }: { onCreated: (id: string) => void }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const deployDraft = useTerminalStore((s) => s.deployDraft);
  const setDeployDraft = useTerminalStore((s) => s.setDeployDraft);
  const qc = useQueryClient();
  const strategiesQ = useQuery({ queryKey: ["v1", "strategies"], queryFn: v1.strategies });
  const strategies = useMemo(() => strategiesQ.data?.items ?? [], [strategiesQ.data?.items]);
  const [strategyId, setStrategyId] = useState(deployDraft?.strategy_id ?? "");
  const [params, setParams] = useState<Record<string, unknown>>(deployDraft?.params ?? {});
  const [sourceRunId, setSourceRunId] = useState<string | undefined>(deployDraft?.source_run_id);
  const [configHash, setConfigHash] = useState<string | undefined>(deployDraft?.config_hash);
  const [mode, setMode] = useState<"paper" | "live">("paper");
  const [capital, setCapital] = useState("1000000");
  const [session, setSession] = useState<Record<string, string>>({});
  const settingsQ = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });
  useEffect(() => {
    if (settingsQ.data) setCapital(settingsQ.data.defaults.default_capital); // SET-02 default pre-fills new deployments
  }, [settingsQ.data]);
  const [risk, setRisk] = useState<Record<string, string>>({});
  const [sizing, setSizing] = useState<SizingForm>(DEFAULT_SIZING);
  const [fno, setFno] = useState<FnoForm>(DEFAULT_FNO);
  const [allowOvernight, setAllowOvernight] = useState(false);
  const [picked, setPicked] = useState<InstrumentV1[]>([]);
  const [universeName, setUniverseName] = useState("");
  const [q, setQ] = useState("");
  const universesQ = useQuery({ queryKey: ["v1", "universes"], queryFn: v1.universes });

  useEffect(() => {
    if (deployDraft) {
      setStrategyId(deployDraft.strategy_id);
      setParams({ ...deployDraft.params });
      setSourceRunId(deployDraft.source_run_id);
      setConfigHash(deployDraft.config_hash);
    }
  }, [deployDraft]);

  useEffect(() => {
    if (!strategyId && strategies.length) setStrategyId(strategies[0].strategy_id);
  }, [strategies, strategyId]);

  const schemaQ = useQuery({
    queryKey: ["v1", "strategy-schema", strategyId],
    queryFn: () => v1.strategySchema(strategyId),
    enabled: Boolean(strategyId),
  });
  useEffect(() => {
    if (schemaQ.data) {
      if (deployDraft && deployDraft.strategy_id === strategyId) {
        setParams({ ...schemaQ.data.defaults, ...deployDraft.params });
      } else {
        setParams({ ...schemaQ.data.defaults });
      }
    }
  }, [schemaQ.data, deployDraft, strategyId]);

  const presetsQ = useQuery({
    queryKey: ["v1", "presets", strategyId],
    queryFn: () => v1.presets(strategyId),
    enabled: Boolean(strategyId),
  });
  const searchQ = useQuery({
    queryKey: ["v1", "instrument-search", q],
    queryFn: () => v1.instruments({ q, limit: 8 }),
    enabled: q.trim().length >= 2,
  });

  const formError = !strategyId
    ? "Select a strategy"
    : picked.length === 0 && !universeName
      ? "Pick at least one instrument (or select a universe)"
      : !(Number(capital) > 0)
        ? "Capital must be > 0"
        : (sizingError(sizing) ?? fnoDeployError(fno, picked.map((p) => p.symbol)));

  const createM = useMutation({
    mutationFn: () => {
      const riskNum: Record<string, number> = {};
      for (const [k, v] of Object.entries(risk)) if (v !== "") riskNum[k] = Number(v);
      const sess = Object.fromEntries(Object.entries(session).filter(([, v]) => v));
      return v1.createDeployment({
        strategy_id: strategyId,
        mode,
        params,
        ...(picked.length ? { instrument_ids: picked.map((p) => p.instrument_id) } : { universe: universeName }),
        capital,
        risk: riskNum,
        sizing: toPayload(sizing),
        ...(fno.enabled ? { fno: toFnoPayload(fno) } : {}),
        allow_overnight: allowOvernight,
        ...(Object.keys(sess).length ? { session: sess } : {}),
        ...(sourceRunId ? { source_run_id: sourceRunId } : {}),
        ...(configHash ? { config_hash: configHash } : {}),
      } as Parameters<typeof v1.createDeployment>[0]);
    },
    onSuccess: (d) => {
      showToast(`Created ${d.deployment_id}`, "ok");
      setDeployDraft(null);
      void qc.invalidateQueries({ queryKey: depKeys.list });
      onCreated(d.deployment_id);
    },
    onError: (e) => showToast(formatError(e), "err"),
  });

  const noStrategies = strategiesQ.isSuccess && strategies.length === 0;
  const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

  return (
    <div className="panel">
      <div className="panel-head"><span>NEW DEPLOYMENT</span></div>
      <div className="panel-body stack">
        {sourceRunId && (
          <div className="mono fs-chrome pos">
            Pre-filled from backtest {sourceRunId}{configHash ? ` (cfg ${configHash.slice(0, 10)})` : ""}.
          </div>
        )}
        {strategiesQ.isError && <ErrorCard err={strategiesQ.error} onRetry={() => void strategiesQ.refetch()} />}
        {noStrategies && (
          <div className="mono muted fs-chrome">
            NO STRATEGIES REGISTERED — deployments need a strategy plugin (docs/guides/strategy-plugins.md).
          </div>
        )}
        <fieldset disabled={noStrategies || strategiesQ.isPending} className="u-b-0 u-p-0 u-m-0">
          <div className="config-form-grid">
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("STRATEGY")}
              <select className="select" value={strategyId} onChange={(e) => setStrategyId(e.target.value)}>
                {strategies.map((s) => <option key={s.strategy_id} value={s.strategy_id}>{s.name} v{s.version}</option>)}
              </select>
            </label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MODE")}
              <select className="select" value={mode} onChange={(e) => setMode(e.target.value as "paper" | "live")}>
                <option value="paper">PAPER (simulated fills)</option>
                <option value="live">LIVE (real money)</option>
              </select>
            </label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("PRESET")}
              <select
                className="select"
                value=""
                onChange={(e) => {
                  const pr = presetsQ.data?.items.find((x) => x.preset_id === e.target.value);
                  if (pr) setParams({ ...(schemaQ.data?.defaults ?? {}), ...pr.params });
                }}
              >
                <option value="">— load a saved preset —</option>
                {presetsQ.data?.items.map((x) => <option key={x.preset_id} value={x.preset_id}>{x.name}</option>)}
              </select>
            </label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("CAPITAL ₹")}
              <input className="input" inputMode="decimal" value={capital} onChange={(e) => setCapital(e.target.value)} />
            </label>
            <label className="u-d-flex u-fd-column u-gap-3px u-gc-span-2">{lbl("INSTRUMENTS (search ≥ 2 chars)")}
              <input className="input" value={q} placeholder="RELIANCE" onChange={(e) => setQ(e.target.value)} />
            </label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("OR UNIVERSE (today's members)")}
              <select className="select" value={universeName} onChange={(e) => setUniverseName(e.target.value)}>
                <option value="">— pick instruments above —</option>
                {(universesQ.data?.items ?? []).map((u) => <option key={u.name} value={u.name}>{u.name} ({u.n_symbols})</option>)}
              </select>
            </label>
          </div>
          {searchQ.data && searchQ.data.items.length > 0 && (
            <div className="u-d-flex u-gap-6px u-fw-wrap u-mt-6px">
              {searchQ.data.items.map((it) => (
                <button
                  key={it.instrument_id}
                  className="btn btn-xs"
                  disabled={picked.some((p) => p.instrument_id === it.instrument_id)}
                  onClick={() => setPicked((p) => [...p, it])}
                >
                  + {it.symbol} <span className="muted">{it.segment}/{it.instrument_type}</span>
                </button>
              ))}
            </div>
          )}
          {picked.length > 0 && (
            <div className="u-d-flex u-gap-6px u-fw-wrap u-mt-6px">
              {picked.map((p) => (
                <button key={p.instrument_id} className="btn btn-xs btn-amber" title="remove"
                  onClick={() => setPicked((x) => x.filter((i) => i.instrument_id !== p.instrument_id))}>
                  {p.symbol} ✕
                </button>
              ))}
            </div>
          )}
          <div className="mt-3">
            {lbl("RISK LIMITS FOR THIS DEPLOYMENT (blank = default; the tighter of these and the global limits applies)")}
            <div className="config-form-grid">
              {RISK_FIELDS.map((f) => (
                <label key={f.key} className="u-d-flex u-fd-column u-gap-3px">{lbl(f.label)}
                  <input className="input" type="number" min={0} value={risk[f.key] ?? ""}
                    onChange={(e) => setRisk({ ...risk, [f.key]: e.target.value })} />
                </label>
              ))}
            </div>
          </div>
          <div className="mt-3">
            <SizingFields value={sizing} onChange={setSizing} />
          </div>
          <div className="mt-3">
            <label className="mono row">
              <input type="checkbox" data-testid="allow-overnight" checked={allowOvernight} onChange={(e) => setAllowOvernight(e.target.checked)} />
              ALLOW OVERNIGHT POSITIONS (CNC / MARGIN product held past square-off; off = everything flattens intraday)
            </label>
          </div>
          <div className="mt-3" data-testid="deploy-fno">
            <FnoFields value={fno} onChange={setFno} live />
            {fno.enabled && (
              <div className="mono muted u-fs-micro u-mt-4px">
                Live/paper F&amp;O: contracts come from the cached Dhan NSE_FNO master (sync instruments in F3) — the nearest <b>expiry code</b> expiries and
                <b> offsets</b> strikes either side of at-the-money are loaded and follow spot. Add each underlying to the instruments above for its price.
                Short options need <b>allow shorts</b>; paper reserves margin as the % of the underlying you set, live asks Dhan's margin calculator.
              </div>
            )}
          </div>
          <div className="mt-3">
            {lbl("SESSION OVERRIDES HH:MM (blank = platform defaults from F8)")}
            <div className="config-form-grid">
              {(["entry_start", "entry_end", "square_off"] as const).map((k) => (
                <label key={k} className="u-d-flex u-fd-column u-gap-3px">{lbl(k.toUpperCase().replace("_", " "))}
                  <input className="input" placeholder={settingsQ.data?.defaults.session[k] ?? "HH:MM"} value={session[k] ?? ""}
                    onChange={(e) => setSession({ ...session, [k]: e.target.value })} />
                </label>
              ))}
            </div>
          </div>
          {mode === "live" && (
            <div className="mono neg u-mt-8px u-fs-chrome">
              LIVE: the deployment is only created here. Starting it requires an all-green pre-flight, a typed confirmation and the promotion gate (F2).
            </div>
          )}
          <div className="mt-3">
            {lbl("STRATEGY PARAMETERS (from schema)")}
            {schemaQ.isError && <ErrorCard err={schemaQ.error} onRetry={() => void schemaQ.refetch()} />}
            {schemaQ.data && <SchemaForm properties={schemaQ.data.schema.properties ?? {}} value={params} onChange={setParams} />}
          </div>
          <div className="u-mt-10px u-d-flex u-gap-10px u-ai-center">
            <button className="btn btn-amber" disabled={Boolean(formError) || createM.isPending} onClick={() => createM.mutate()}>
              {createM.isPending ? "CREATING…" : mode === "live" ? "CREATE (LIVE)" : "CREATE (PAPER)"}
            </button>
            {formError && <span className="mono muted fs-chrome">{formError}</span>}
          </div>
        </fieldset>
      </div>
    </div>
  );
}
