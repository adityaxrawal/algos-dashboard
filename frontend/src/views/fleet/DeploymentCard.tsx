import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Pause, Play, Scale, Square } from "lucide-react";
import { formatError } from "../../api/errors";
import { v1, type DeploymentState, type DeploymentV1 } from "../../api/v1";
import { depKeys } from "../../hooks/depKeys";
import { useTerminalStore } from "../../store/terminalStore";
import { fmtAge } from "../../utils/timeFormat";
import { edgeBadge, fmtSizeFactor } from "../../utils/intervention";
import { LiveStartDialog } from "./LiveStartDialog";
import { ReasonDialog, type Intervention } from "./ReasonDialog";
import { StopDialog } from "./StopDialog";

const STATE_BADGE: Record<DeploymentState, string> = {
  created: "badge",
  preflight: "badge-amber",
  running: "badge-pos",
  pausing: "badge-amber",
  paused: "badge-amber",
  stopping: "badge-amber",
  stopped: "badge",
  errored: "badge-neg",
  failed: "badge-neg",
};
const STARTABLE: DeploymentState[] = ["created", "stopped", "failed"];

function heartbeatText(d: DeploymentV1): { label: string; stale: boolean } {
  if (!d.last_heartbeat_at) return { label: "no heartbeat", stale: false };
  const ageS = (Date.now() - new Date(d.last_heartbeat_at).getTime()) / 1000;
  const stale = d.state === "running" && ageS > 15;
  return { label: `hb ${fmtAge(d.last_heartbeat_at)}${stale ? " STALE" : ""}`, stale };
}

function testedBadgeMeta(d: DeploymentV1) {
  return {
    testedCls: d.tested ? "badge-pos" : "badge-amber",
    testedText: d.tested ? "TESTED ✓" : "UNTESTED",
    testedTitle: d.config_hash ? `cfg ${d.config_hash}` : "no tested config hash",
  };
}

function cardHeaderBadges(d: DeploymentV1, live: boolean) {
  const hb = heartbeatText(d);
  return {
    liveCls: live ? "badge-neg" : "badge-muted",
    liveText: live ? "LIVE" : "PAPER",
    ...testedBadgeMeta(d),
    hbCls: hb.stale ? "amber" : "muted",
    hbLabel: hb.label,
  };
}

function CardHeader({ d, live, breakerBlocked }: { d: DeploymentV1; live: boolean; breakerBlocked: boolean }) {
  const b = cardHeaderBadges(d, live);
  return (
    <div className="u-d-flex u-gap-8px u-ai-center u-fw-wrap">
      <span className="mono cyan">{d.strategy_id}</span>
      <span className={`badge ${STATE_BADGE[d.state]}`}>{d.state.toUpperCase()}</span>
      <span className={`badge ${b.liveCls}`}>{b.liveText}</span>
      <span className={`badge ${b.testedCls}`} title={b.testedTitle}>{b.testedText}</span>
      {d.timeframe && <span className="badge badge-muted" title="bar timeframe the loop runs">{d.timeframe.toUpperCase()}</span>}
      {d.gate && (
        <span className="badge badge-pos" title="created from a gated config: the §6.2 selected parameters, after the hold-out passed">
          GATED {d.gate.prereg}{d.gate.underlying ? ` ${d.gate.underlying}` : ""}
        </span>
      )}
      <EdgeBadge d={d} />
      {(d.size_factor ?? 1) < 1 && (
        <span className="badge badge-amber" title="new entries are scaled by this factor (edge-decay halving or a manual size change)">
          SIZE {fmtSizeFactor(d.size_factor)}
        </span>
      )}
      {breakerBlocked && <span className="badge badge-neg">BLOCKED BY SLEEVE BREAKER</span>}
      <span className="u-flex-1" />
      <span className={`mono ${b.hbCls}`} style={{ fontSize: "var(--fs-micro)" }}>{b.hbLabel}</span>
    </div>
  );
}

function EdgeBadge({ d }: { d: DeploymentV1 }) {
  const b = edgeBadge(d.edge);
  return b ? <span className={`badge ${b.cls}`} title={`edge-decay monitor: ${b.title}`}>{b.text}</span> : null;
}

function startLabelFor(live: boolean, state: DeploymentState): string {
  if (live) return "GO LIVE";
  return state === "failed" ? "RETRY" : "START";
}

function StartCardButton({
  state, live, busy, onStartLive, onStartPaper,
}: {
  state: DeploymentState; live: boolean; busy: boolean; onStartLive: () => void; onStartPaper: () => void;
}) {
  if (!STARTABLE.includes(state)) return null;
  const cls = live ? "btn-neg" : "btn-amber";
  return (
    <button className={`btn btn-xs ${cls}`} disabled={busy} onClick={() => (live ? onStartLive() : onStartPaper())}>
      <Play size={11} /> {startLabelFor(live, state)}
    </button>
  );
}

function CardActions({
  d,
  live,
  busy,
  onStartLive,
  onStop,
  onAction,
  onIntervene,
}: {
  d: DeploymentV1;
  live: boolean;
  busy: boolean;
  onStartLive: () => void;
  onStop: () => void;
  onAction: (a: "start" | "pause" | "stop") => void;
  onIntervene: (k: Intervention) => void;
}) {
  const stoppable = ["created", "running", "paused", "errored"].includes(d.state);
  return (
    <div className="u-d-flex u-gap-6px u-mt-6px">
      <StartCardButton state={d.state} live={live} busy={busy} onStartLive={onStartLive} onStartPaper={() => onAction("start")} />
      {d.state === "paused" && (
        <button className="btn btn-xs btn-amber" disabled={busy} onClick={() => onIntervene("resume")}><Play size={11} /> RESUME</button>
      )}
      {d.state === "running" && (
        <button className="btn btn-xs" disabled={busy} onClick={() => onIntervene("pause")}><Pause size={11} /> PAUSE</button>
      )}
      {["created", "running", "paused"].includes(d.state) && (
        <button className="btn btn-xs" disabled={busy} title="size factor for new entries (needs a reason)" onClick={() => onIntervene("size")}>
          <Scale size={11} /> SIZE {fmtSizeFactor(d.size_factor)}
        </button>
      )}
      {stoppable && (
        <button className="btn btn-xs btn-neg" disabled={busy} onClick={onStop}><Square size={11} /> STOP</button>
      )}
    </div>
  );
}

function onCardKeyDown(e: React.KeyboardEvent, onSelect: () => void) {
  if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
    e.preventDefault();
    onSelect();
  }
}

function cardStyle(selected: boolean, live: boolean): React.CSSProperties {
  return {
    cursor: "pointer",
    outline: selected ? "1px solid var(--amber)" : undefined,
    borderColor: live ? "var(--neg)" : undefined,
  };
}

function DeploymentDialogs({
  dep, liveOpen, stopOpen, onCloseLive, onCloseStop,
}: {
  dep: DeploymentV1; liveOpen: boolean; stopOpen: boolean; onCloseLive: () => void; onCloseStop: () => void;
}) {
  return (
    <>
      {liveOpen && <LiveStartDialog dep={dep} onClose={onCloseLive} />}
      {stopOpen && <StopDialog dep={dep} onClose={onCloseStop} />}
    </>
  );
}

export function DeploymentCard({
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
  const [intervention, setIntervention] = useState<Intervention | null>(null);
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

  const busy = act.isPending || ["preflight", "pausing", "stopping"].includes(d.state);
  const live = d.mode === "live";

  return (
    <div
      className="kpi-box"
      role="button"
      tabIndex={0}
      style={cardStyle(selected, live)}
      onClick={(e) => { if (!(e.target as HTMLElement).closest("button")) onSelect(); }}
      onKeyDown={(e) => onCardKeyDown(e, onSelect)}
    >
      {intervention && <ReasonDialog dep={d} kind={intervention} onClose={() => setIntervention(null)} />}
      <DeploymentDialogs dep={d} liveOpen={liveOpen} stopOpen={stopOpen} onCloseLive={() => setLiveOpen(false)} onCloseStop={() => setStopOpen(false)} />
      <CardHeader d={d} live={live} breakerBlocked={breakerBlocked} />
      <div className="mono muted fs-micro">{d.deployment_id} · ₹{d.capital} · {d.instrument_ids.length} instr.</div>
      {d.error && <div className="mono neg fs-micro">{d.error}</div>}
      <CardActions
        d={d}
        live={live}
        busy={busy}
        onStartLive={() => setLiveOpen(true)}
        onStop={() => setStopOpen(true)}
        onAction={(a) => act.mutate(a)}
        onIntervene={setIntervention}
      />
    </div>
  );
}
