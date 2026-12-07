import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type RiskEvent, type RiskLimitsResp } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { HCell } from "../../components/ui";
import { depKeys } from "../../hooks/depKeys";
import { useUrlState } from "../../hooks/useUrlState";
import { useTerminalStore } from "../../store/terminalStore";

type LimitKey = "max_daily_loss" | "max_open_positions" | "max_orders_per_day" | "max_position_value" | "max_total_capital" | "max_symbol_concentration_pct";
const LIMIT_FIELDS: { key: LimitKey; label: string }[] = [
  { key: "max_daily_loss", label: "MAX DAILY LOSS ₹" },
  { key: "max_open_positions", label: "MAX OPEN POSITIONS" },
  { key: "max_orders_per_day", label: "MAX ORDERS / DAY" },
  { key: "max_position_value", label: "MAX POSITION VALUE ₹ (raises the live ₹50,000 cap)" },
  { key: "max_total_capital", label: "MAX TOTAL CAPITAL ₹ ACROSS ACTIVE DEPLOYMENTS (checked at start)" },
  { key: "max_symbol_concentration_pct", label: "MAX % OF CAPITAL IN ONE SYMBOL, ALL DEPLOYMENTS COMBINED" },
];

const EVENT_LABEL: Record<string, (e: RiskEvent) => string> = {
  kill_switch: (e) => `KILL ${e.action.toUpperCase()}`,
  limit_breach: () => "LIMIT BREACH",
  risk_reject: () => "RISK REJECT",
};

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

function csv(rows: Record<string, unknown>[]) {
  if (rows.length === 0) return "";
  const keys = Object.keys(rows[0]);
  return [keys.join(","), ...rows.map((r) => keys.map((k) => JSON.stringify(r[k] ?? "")).join(","))].join("\n");
}

function download(name: string, body: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([body], { type: "text/csv" }));
  a.download = name;
  a.click();
}

function formatEventLabel(e: RiskEvent) {
  const labelFn = EVENT_LABEL[e.type];
  return labelFn ? labelFn(e) : "RISK REJECT";
}

function riskEventMeta(e: RiskEvent) {
  const depPrefix = e.deployment_id ? `${e.deployment_id} ` : "";
  return {
    label: formatEventLabel(e),
    cls: e.type === "kill_switch" ? "neg" : "amber",
    depPrefix,
    sym: e.symbol ?? "",
  };
}

function RiskEventRow({ e }: { e: RiskEvent }) {
  const m = riskEventMeta(e);
  return (
    <div className="mono fs-micro">
      <span className="muted">{e.ts.slice(0, 19)}</span>{" "}
      <span className={m.cls}>{m.label}</span>{" "}
      {m.depPrefix}{m.sym} — {e.reason} <span className="muted">({e.actor})</span>
    </div>
  );
}

function RiskEventsBody({
  eventsQ,
  events,
}: {
  eventsQ: { isError: boolean; isSuccess: boolean; error: unknown; refetch: () => Promise<unknown> };
  events: RiskEvent[];
}) {
  if (eventsQ.isError) return <ErrorCard err={eventsQ.error} onRetry={() => void eventsQ.refetch()} />;
  if (eventsQ.isSuccess && events.length === 0) return <div className="mono muted">NO RISK EVENTS — GOOD DAY.</div>;
  return <>{events.map((e) => <RiskEventRow key={e.event_id} e={e} />)}</>;
}

export function RiskEventsPanel() {
  const [evType, setEvType] = useUrlState("evtype");
  const eventsQ = useQuery({
    queryKey: [...depKeys.risk, "events", evType],
    queryFn: () => v1.riskEvents({ type: evType || undefined, limit: 50 }),
    refetchInterval: 10_000,
  });
  const events: RiskEvent[] = eventsQ.data?.items ?? [];

  return (
    <HCell span={4}>
      <div className="panel">
        <div className="panel-head">
          <span>RISK EVENTS</span>
          <div className="u-d-flex u-gap-6px">
            <select className="select" aria-label="event type" value={evType} onChange={(e) => setEvType(e.target.value)}>
              <option value="">ALL</option><option value="kill_switch">KILL SWITCH</option><option value="limit_breach">LIMIT BREACH</option><option value="risk_reject">RISK REJECT</option>
            </select>
            <button className="btn btn-xs" disabled={events.length === 0} onClick={() => download("risk-events.csv", csv(events as unknown as Record<string, unknown>[]))}>EXPORT CSV</button>
          </div>
        </div>
        <div className="panel-body u-ov-auto u-maxh-240px">
          <RiskEventsBody eventsQ={eventsQ} events={events} />
        </div>
      </div>
    </HCell>
  );
}

function EngageKillDialog({
  layers,
  reason,
  busy,
  onEngage,
  onClose,
}: {
  layers: { l2: boolean; l3: boolean };
  reason: string;
  busy: boolean;
  onEngage: () => void;
  onClose: () => void;
}) {
  return (
    <TypedConfirm title="ENGAGE KILL SWITCH" phrase="KILL" actionLabel="ENGAGE" busy={busy} onConfirm={onEngage} onCancel={onClose}>
      <div className="mono u-fs-chrome u-lh-1-6">
        Layer 1: every deployment pauses, new entries are blocked and intraday positions are flattened.<br />
        {layers.l2 && <>Layer 2: all working broker orders are cancelled and all broker positions closed.<br /></>}
        {layers.l3 && <span className="neg">Layer 3: the Dhan account kill switch is activated — trading is disabled for the rest of the day.<br /></span>}
        Reason: {reason}
      </div>
    </TypedConfirm>
  );
}

function KillSwitchDialogs({
  dialog,
  layers,
  reason,
  engageBusy,
  releaseBusy,
  onEngage,
  onRelease,
  onClose,
}: {
  dialog: "engage" | "release" | null;
  layers: { l2: boolean; l3: boolean };
  reason: string;
  engageBusy: boolean;
  releaseBusy: boolean;
  onEngage: () => void;
  onRelease: () => void;
  onClose: () => void;
}) {
  if (dialog === "engage") {
    return <EngageKillDialog layers={layers} reason={reason} busy={engageBusy} onEngage={onEngage} onClose={onClose} />;
  }
  if (dialog === "release") {
    return (
      <TypedConfirm title="RELEASE KILL SWITCH" phrase="RELEASE" actionLabel="RELEASE" danger={false} busy={releaseBusy} onConfirm={onRelease} onCancel={onClose}>
        <div className="mono fs-chrome">Deployments stay paused. Recorded in the audit log with this reason: {reason}</div>
      </TypedConfirm>
    );
  }
  return null;
}

function KillSwitchEngagedLine({ engaged, ks }: { engaged: boolean; ks: RiskLimitsResp["kill_switch"] | undefined }) {
  if (!engaged || !ks) return null;
  return <div className="mono neg fs-chrome">since {ks.since} by {ks.actor}: {ks.reason}</div>;
}

function KillSwitchBody({
  limitsQ,
  reason,
  setReason,
  layers,
  setLayers,
  engaged,
  engageDisabled,
  releaseDisabled,
  onEngageClick,
  onReleaseClick,
}: {
  limitsQ: { data?: RiskLimitsResp; isError: boolean; error: unknown; refetch: () => Promise<unknown> };
  reason: string;
  setReason: (v: string) => void;
  layers: { l2: boolean; l3: boolean };
  setLayers: (v: { l2: boolean; l3: boolean }) => void;
  engaged: boolean;
  engageDisabled: boolean;
  releaseDisabled: boolean;
  onEngageClick: () => void;
  onReleaseClick: () => void;
}) {
  return (
    <div className="panel-body u-d-flex u-fd-column u-gap-8px">
      {limitsQ.isError && <ErrorCard err={limitsQ.error} onRetry={() => void limitsQ.refetch()} />}
      <KillSwitchEngagedLine engaged={engaged} ks={limitsQ.data?.kill_switch} />
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("REASON (required, audited)")}
        <input className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="why?" />
      </label>
      <div className="mono u-fs-chrome u-d-flex u-gap-14px u-fw-wrap">
        <span>Layer 1 — engine: pause all, flatten intraday (always)</span>
        <label><input type="checkbox" checked={layers.l2} onChange={(e) => setLayers({ ...layers, l2: e.target.checked })} /> Layer 2 — cancel all + close all via broker API</label>
        <label><input type="checkbox" checked={layers.l3} onChange={(e) => setLayers({ ...layers, l3: e.target.checked })} /> Layer 3 — Dhan account kill switch (blocks the account for the day; only when flat)</label>
      </div>
      <div className="u-d-flex u-gap-8px">
        <button className="btn btn-neg" disabled={engageDisabled} onClick={onEngageClick}>ENGAGE</button>
        <button className="btn btn-amber" disabled={releaseDisabled} onClick={onReleaseClick}>RELEASE</button>
      </div>
      <div className="muted mono fs-micro">
        Release only clears the flag; each deployment must be resumed manually (F1). With live exposure it also needs a clean broker reconciliation.
      </div>
    </div>
  );
}

function useKillSwitchMutations(
  reason: string,
  layers: { l2: boolean; l3: boolean },
  onDone: () => void,
  onRefresh: () => void,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const engageM = useMutation({
    mutationFn: () => {
      const ls = [1, ...(layers.l2 ? [2] : []), ...(layers.l3 ? [3] : [])];
      return v1.engageKillSwitch(reason.trim(), ls.length > 1 ? { layers: ls, confirm: "KILL" } : {});
    },
    onSuccess: () => { showToast("KILL SWITCH ENGAGED — all deployments paused", "err"); onDone(); onRefresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const releaseM = useMutation({
    mutationFn: () => v1.releaseKillSwitch(reason.trim(), "RELEASE"),
    onSuccess: () => { showToast("Kill switch released — deployments stay paused until resumed", "ok"); onDone(); onRefresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return { engageM, releaseM };
}

function killSwitchPanelState(
  engaged: boolean,
  reason: string,
  engagePending: boolean,
  releasePending: boolean,
) {
  const noReason = !reason.trim();
  if (engaged) {
    return { badgeCls: "badge-neg", badgeText: "ENGAGED", engageDisabled: true, releaseDisabled: noReason || releasePending };
  }
  return { badgeCls: "badge-pos", badgeText: "OFF", engageDisabled: noReason || engagePending, releaseDisabled: true };
}

export function KillSwitchPanel({
  limitsQ,
  onRefresh,
}: {
  limitsQ: { data?: RiskLimitsResp; isError: boolean; error: unknown; refetch: () => Promise<unknown> };
  onRefresh: () => void;
}) {
  const [reason, setReason] = useState("");
  const [layers, setLayers] = useState<{ l2: boolean; l3: boolean }>({ l2: false, l3: false });
  const [dialog, setDialog] = useState<"engage" | "release" | null>(null);
  const { engageM, releaseM } = useKillSwitchMutations(reason, layers, () => { setReason(""); setDialog(null); }, onRefresh);

  const engaged = Boolean(limitsQ.data?.kill_switch.engaged);
  const st = killSwitchPanelState(engaged, reason, engageM.isPending, releaseM.isPending);
  return (
    <HCell span={5}>
      <div className="panel">
        <div className="panel-head">
          <span>KILL SWITCH</span>
          <span className={`badge ${st.badgeCls}`}>{st.badgeText}</span>
        </div>
        <KillSwitchBody
          limitsQ={limitsQ} reason={reason} setReason={setReason} layers={layers} setLayers={setLayers}
          engaged={engaged} engageDisabled={st.engageDisabled}
          releaseDisabled={st.releaseDisabled}
          onEngageClick={() => setDialog("engage")} onReleaseClick={() => setDialog("release")}
        />
      </div>
      <KillSwitchDialogs
        dialog={dialog} layers={layers} reason={reason}
        engageBusy={engageM.isPending} releaseBusy={releaseM.isPending}
        onEngage={() => engageM.mutate()} onRelease={() => releaseM.mutate()} onClose={() => setDialog(null)}
      />
    </HCell>
  );
}

function globalLimitsMeta(data: RiskLimitsResp | undefined) {
  if (!data) return "0 active deployments · ₹0 committed · updated never";
  const u = data.usage;
  return `${u.active_deployments} active deployments · ₹${u.committed_capital} committed · updated ${data.updated_at ?? "never"}`;
}

function LimitsFieldsGrid({
  draft,
  onChange,
}: {
  draft: Record<string, string>;
  onChange: (key: string, val: string) => void;
}) {
  return (
    <div className="config-form-grid">
      {LIMIT_FIELDS.map((f) => (
        <label key={f.key} className="u-d-flex u-fd-column u-gap-3px">{lbl(f.label)}
          <input className="input" inputMode="decimal" value={draft[f.key] ?? ""} placeholder="no limit" onChange={(e) => onChange(f.key, e.target.value)} />
        </label>
      ))}
    </div>
  );
}

function RemoveLossLimitConfirm({
  open,
  busy,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  if (!open) return null;
  return (
    <TypedConfirm title="REMOVE DAILY LOSS LIMIT" phrase="REMOVE" actionLabel="SAVE WITHOUT LIMIT" busy={busy} onConfirm={onConfirm} onCancel={onCancel}>
      <div className="mono fs-chrome">Live deployments cannot start without a global max daily loss.</div>
    </TypedConfirm>
  );
}

export function GlobalLimitsPanel({
  limitsQ,
  onRefresh,
}: {
  limitsQ: { data?: RiskLimitsResp };
  onRefresh: () => void;
}) {
  const showToast = useTerminalStore((s) => s.showToast);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [limitsConfirm, setLimitsConfirm] = useState(false);

  useEffect(() => {
    const limits = limitsQ.data?.limits;
    if (limits) setDraft(Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, limits[f.key] ?? ""])));
  }, [limitsQ.data]);

  const body = () => Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, draft[f.key] === "" ? null : draft[f.key]]));
  const saveM = useMutation({
    mutationFn: () => v1.putRiskLimits(body()),
    onSuccess: () => { showToast("Limits saved (applied at each deployment's next start)", "ok"); setLimitsConfirm(false); onRefresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });

  const dailyUnset = draft.max_daily_loss === "" && Boolean(limitsQ.data?.limits.max_daily_loss);
  return (
    <HCell span={7}>
      <div className="panel">
        <div className="panel-head">
          <span>GLOBAL LIMITS</span>
          <span className="muted mono fs-micro">{globalLimitsMeta(limitsQ.data)}</span>
        </div>
        <div className="panel-body">
          <LimitsFieldsGrid draft={draft} onChange={(k, v) => setDraft({ ...draft, [k]: v })} />
          <div className="u-mt-8px">
            <button className="btn btn-amber" disabled={saveM.isPending} onClick={() => (dailyUnset ? setLimitsConfirm(true) : saveM.mutate())}>SAVE LIMITS</button>
            <span className="muted mono u-fs-micro u-ml-10px">applied when a deployment starts; the tighter of global and per-deployment caps wins</span>
          </div>
        </div>
      </div>
      <RemoveLossLimitConfirm open={limitsConfirm} busy={saveM.isPending} onConfirm={() => saveM.mutate()} onCancel={() => setLimitsConfirm(false)} />
    </HCell>
  );
}
