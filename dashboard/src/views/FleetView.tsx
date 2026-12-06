import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pause, Play, Square } from "lucide-react";
import { formatError } from "../api/client";
import { v1, type DeploymentState, type DeploymentV1 } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { depKeys } from "../hooks/useDeploymentStream";
import { useTerminalStore } from "../store/terminalStore";
import { fmtDec, sumDec } from "../utils/decimal";
import { fmtAge } from "../utils/format";
import { CreateDeployment } from "./fleet/CreateDeployment";
import { LiveStartDialog } from "./fleet/LiveStartDialog";
import { StopDialog } from "./fleet/StopDialog";
import { DeploymentDetail } from "./fleet/DeploymentDetail";
import { HCell, HGrid } from "../components/ui";
import { Loading } from "../components/ui/States";

/**
 * Deployments (F1) — DASHBOARD_SPEC §7/§8 on DEP-01..11 + RT-01: paper, and live behind the typed pre-flight gate.
 */

const STATE_BADGE: Record<DeploymentState, string> = {
  created: "badge", preflight: "badge-amber", running: "badge-pos", pausing: "badge-amber", paused: "badge-amber",
  stopping: "badge-amber", stopped: "badge", errored: "badge-neg", failed: "badge-neg",
};
const STARTABLE: DeploymentState[] = ["created", "stopped", "failed"];

function Card({
  d,
  selected,
  breakerBlocked,
  onSelect,
}: {
  d: DeploymentV1;
  selected: boolean;
  breakerBlocked: boolean;
  onSelect: () => void;
}) {
  const showToast = useTerminalStore((s) => s.showToast);
  const [liveOpen, setLiveOpen] = useState(false);
  const [stopOpen, setStopOpen] = useState(false);
  const qc = useQueryClient();
  const act = useMutation({
    mutationFn: (a: "start" | "pause" | "stop") => v1.deploymentAction(d.deployment_id, a),
    onSuccess: (_r, a) => {
      showToast(`${d.deployment_id}: ${a} OK`, "ok");
      void qc.invalidateQueries({ queryKey: depKeys.list });
    },
    onError: (e) => {
      showToast(formatError(e), "err");
      void qc.invalidateQueries({ queryKey: depKeys.list });
    },
  });
  const hbAge = d.last_heartbeat_at ? (Date.now() - new Date(d.last_heartbeat_at).getTime()) / 1000 : null;
  const stale = d.state === "running" && hbAge !== null && hbAge > 15;
  const busy = act.isPending || ["preflight", "pausing", "stopping"].includes(d.state);
  const live = d.mode === "live";
  return (
    <div
      className="kpi-box"
      role="button"
      tabIndex={0}
      style={{ cursor: "pointer", outline: selected ? "1px solid var(--amber)" : undefined, borderColor: live ? "var(--neg)" : undefined }}
      onClick={(e) => { if (!(e.target as HTMLElement).closest("button")) onSelect(); }}
      onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onSelect(); } }}
    >
      {liveOpen && <LiveStartDialog dep={d} onClose={() => setLiveOpen(false)} />}
      {stopOpen && <StopDialog dep={d} onClose={() => setStopOpen(false)} />}
      <div className="u-d-flex u-gap-8px u-ai-center u-fw-wrap">
        <span className="mono cyan">{d.strategy_id}</span>
        <span className={`badge ${STATE_BADGE[d.state]}`}>{d.state.toUpperCase()}</span>
        <span className={`badge ${live ? "badge-neg" : "badge-muted"}`}>{live ? "LIVE" : "PAPER"}</span>
        <span className={`badge ${d.tested ? "badge-pos" : "badge-amber"}`} title={d.config_hash ? `cfg ${d.config_hash}` : "no tested config hash"}>
          {d.tested ? "TESTED ✓" : "UNTESTED"}
        </span>
        {breakerBlocked && <span className="badge badge-neg">BLOCKED BY SLEEVE BREAKER</span>}
        <span className="u-flex-1" />
        <span className={`mono ${stale ? "amber" : "muted"}`} style={{ fontSize: "var(--fs-micro)" }}>
          {d.last_heartbeat_at ? `hb ${fmtAge(d.last_heartbeat_at)}${stale ? " STALE" : ""}` : "no heartbeat"}
        </span>
      </div>
      <div className="mono muted fs-micro">
        {d.deployment_id} · ₹{d.capital} · {d.instrument_ids.length} instr.
      </div>
      {d.error && <div className="mono neg fs-micro">{d.error}</div>}
      <div className="u-d-flex u-gap-6px u-mt-6px">
        {STARTABLE.includes(d.state) && (
          <button className={`btn btn-xs ${live ? "btn-neg" : "btn-amber"}`} disabled={busy} onClick={() => (live ? setLiveOpen(true) : act.mutate("start"))}>
            <Play size={11} /> {live ? "GO LIVE" : d.state === "failed" ? "RETRY" : "START"}
          </button>
        )}
        {d.state === "paused" && (
          <button className="btn btn-xs btn-amber" disabled={busy} onClick={() => act.mutate("start")}>
            <Play size={11} /> RESUME
          </button>
        )}
        {d.state === "running" && (
          <button className="btn btn-xs" disabled={busy} onClick={() => act.mutate("pause")}><Pause size={11} /> PAUSE</button>
        )}
        {["created", "running", "paused", "errored"].includes(d.state) && (
          <button className="btn btn-xs btn-neg" disabled={busy} onClick={() => setStopOpen(true)}><Square size={11} /> STOP</button>
        )}
      </div>
    </div>
  );
}

export function FleetView() {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const focusId = useTerminalStore((s) => s.focusDeploymentId);
  const clearFocus = useTerminalStore((s) => s.clearFocusDeployment);
  const deployDraft = useTerminalStore((s) => s.deployDraft);
  useEffect(() => {
    if (deployDraft) setShowCreate(true);
  }, [deployDraft]);
  useEffect(() => {
    if (focusId) {
      setSelectedId(focusId); // deep link from Monitor
      clearFocus();
    }
  }, [focusId, clearFocus]);
  const listQ = useQuery({ queryKey: depKeys.list, queryFn: () => v1.deployments({ limit: 100 }), refetchInterval: 10_000 });
  const riskQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  const breakersQ = useQuery({ queryKey: ["v1", "risk", "breakers"], queryFn: v1.riskBreakers, refetchInterval: 15_000, staleTime: 10_000 });
  const trippedScopes = new Set((breakersQ.data?.items ?? []).filter((b) => b.tripped).map((b) => b.scope));
  const [extraDeps, setExtraDeps] = useState<DeploymentV1[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  useEffect(() => {
    setExtraDeps([]);
    setNextCursor(listQ.data?.has_more ? listQ.data.next_cursor : null);
  }, [listQ.data]);

  const items = [...(listQ.data?.items ?? []), ...extraDeps];
  const selected = items.find((d) => d.deployment_id === selectedId) ?? null;
  const running = items.filter((d) => d.state === "running").length;
  const capital = sumDec(items.filter((d) => ["running", "paused", "pausing"].includes(d.state)).map((d) => d.capital));
  const ks = riskQ.data?.kill_switch;
  const hasLive = items.some((d) => d.mode === "live");
  const reconQ = useQuery({ queryKey: ["v1", "reconciliation"], queryFn: v1.reconciliation, enabled: hasLive, refetchInterval: 15_000 });
  const recon = reconQ.data;

  return (
    <div className="stack">
      {ks?.engaged && (
        <div className="panel"><div className="panel-body mono neg fs-chrome">
          KILL SWITCH ENGAGED since {ks.since} — {ks.reason}. Start/resume is blocked until it is released (F5).
        </div></div>
      )}
      {hasLive && recon && recon.status !== "match" && (
        <div className="panel"><div className="panel-body mono neg fs-chrome">
          RECONCILIATION {recon.status.toUpperCase()}{recon.stale ? " (STALE)" : ""} — broker vs local differ ({recon.diffs.length} position diff(s)). Resolve or acknowledge on F9 BROKER.
        </div></div>
      )}
      <HGrid>
      <HCell span={showCreate ? 7 : 12}>
      <div className="panel" style={hasLive ? { borderColor: "var(--neg)" } : undefined}>
        <div className="panel-head">
          <span>DEPLOYMENTS{hasLive ? " — LIVE ACTIVE" : " (PAPER)"}</span>
          <button className="btn btn-xs btn-amber" onClick={() => setShowCreate((v) => !v)}>{showCreate ? "CLOSE" : "+ NEW"}</button>
        </div>
        <div className="panel-body stack">
          <div className="kpi-strip">
            <div className="kpi-box"><div className="kpi-label">RUNNING</div><div className="kpi-val">{running}/{items.length}</div></div>
            <div className="kpi-box"><div className="kpi-label">ACTIVE CAPITAL ₹</div><div className="kpi-val">{fmtDec(capital, { dp: 0 })}</div></div>
            <div className="kpi-box"><div className="kpi-label">KILL SWITCH</div><div className={`kpi-val ${ks?.engaged ? "neg" : "pos"}`}>{ks?.engaged ? "ENGAGED" : "OFF"}</div></div>
          </div>
          {listQ.isPending && <Loading />}
          {listQ.isError && <ErrorCard err={listQ.error} onRetry={() => void listQ.refetch()} />}
          {listQ.isSuccess && items.length === 0 && (
            <div className="mono muted fs-chrome">No deployments yet — create one with “+ NEW”.</div>
          )}
          <div className="u-d-grid u-gtc-repeat-auto-fill-minmax-280px-1fr u-gap-8px">
            {items.map((d) => {
              const isFno = Boolean((d as unknown as { fno?: { enabled?: boolean } }).fno?.enabled) ||
                d.instrument_ids.some((i) => i.startsWith("NSE_FNO:") || i.startsWith("MCX_FO:"));
              const blocked = trippedScopes.has("account") || trippedScopes.has(isFno ? "fno" : "equity");
              return <Card key={d.deployment_id} d={d} selected={d.deployment_id === selectedId} breakerBlocked={blocked} onSelect={() => setSelectedId(d.deployment_id)} />;
            })}
          </div>
          {nextCursor && (
            <button
              type="button"
              className="btn btn-xs"
              onClick={async () => {
                const p = await v1.deployments({ limit: 100, cursor: nextCursor });
                setExtraDeps((prev) => [...prev, ...p.items]);
                setNextCursor(p.has_more ? p.next_cursor : null);
              }}
            >
              LOAD MORE DEPLOYMENTS
            </button>
          )}
        </div>
      </div>
      </HCell>
      {showCreate && <HCell span={5}><CreateDeployment onCreated={(id) => { setSelectedId(id); setShowCreate(false); }} /></HCell>}
      </HGrid>
      {selected && <DeploymentDetail dep={selected} />}
    </div>
  );
}
