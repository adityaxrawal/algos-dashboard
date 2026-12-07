import { useSyncExternalStore } from "react";
import { getLatency, subscribeLatency } from "../../api/latency";
import { useNow } from "../../hooks/useNow";
import { useTerminalStore } from "../../store/terminalStore";
import { getISTClock } from "../../utils/timeFormat";
import { streamAgeLevel } from "../../utils/streamAge";

const LEVEL_CLS = { bad: "neg", warn: "amber", ok: "pos", off: "muted" } as const;
const TOAST_CLS = { err: "neg", ok: "pos", info: "amber" } as const;

function idleStatus(wsConnected: boolean) {
  return wsConnected
    ? { text: "READY", cls: "pos" }
    : { text: "READY · TELEMETRY WS DOWN", cls: "muted" };
}

function resolveStatus(
  toast: { text: string; level: "ok" | "err" | "info" } | null,
  apiError: string | null,
  activeJob: { job_id: string; kind: string; status: string; progress: number } | undefined,
  wsConnected: boolean,
) {
  if (toast) return { text: toast.text, cls: TOAST_CLS[toast.level] };
  if (apiError) return { text: `API ERROR: ${apiError}`, cls: "neg" };
  if (activeJob) {
    return { text: `JOB ${activeJob.job_id} [${activeJob.kind}] ${activeJob.status.toUpperCase()} ${activeJob.progress}%`, cls: "amber" };
  }
  return idleStatus(wsConnected);
}

function latencyClass(ms: number | null): string {
  if (ms === null) return "muted";
  if (ms > 1500) return "neg";
  return ms > 500 ? "amber" : "";
}

export function StatusBar() {
  const toast = useTerminalStore((s) => s.toast);
  const apiError = useTerminalStore((s) => s.apiError);
  const jobs = useTerminalStore((s) => s.jobs);
  const wsConnected = useTerminalStore((s) => s.wsConnected);
  const streamConnected = useTerminalStore((s) => s.streamConnected);
  const streamLastAt = useTerminalStore((s) => s.streamLastAt);
  const setHelpOpen = useTerminalStore((s) => s.setHelpOpen);
  const now = useNow(1000);
  const lat = useSyncExternalStore(subscribeLatency, getLatency);
  const age = streamLastAt ? Math.max(0, Math.round((now - streamLastAt) / 1000)) : null;
  const level = streamAgeLevel(age, streamConnected);
  const activeJob = jobs.find((j) => j.status === "running" || j.status === "queued");
  const phase = getISTClock(now).phase;

  const status = resolveStatus(toast, apiError, activeJob, wsConnected);
  const latCls = latencyClass(lat.medianMs);
  return (
    <footer className="term-footer">
      <div className="foot-left">
        <span className={`foot-item ${LEVEL_CLS[level]}`} title="Age of the last real-time frame">
          RT {level === "off" ? "OFF" : `${age}s`}
        </span>
        <span className={`foot-item ${latCls}`} title="Median of the last 20 API calls (last: time to response headers)">
          API {lat.medianMs === null ? "—" : `${lat.medianMs}ms`}
        </span>
        <span className="foot-item muted">SESSION {phase}</span>
      </div>
      <span className={`foot-status ${status.cls}`} aria-live="polite">{status.text}</span>
      <div className="foot-right">
        <button className="foot-link" onClick={() => setHelpOpen(true)}>? KEYS</button>
        <span className="muted">⌘K GO TO</span>
      </div>
    </footer>
  );
}
