import { useSyncExternalStore } from "react";
import { getLatency, subscribeLatency } from "../../api/latency";
import { useNow } from "../../hooks/useNow";
import { useTerminalStore } from "../../store/terminalStore";
import { getISTClock } from "../../utils/format";
import { streamAgeLevel } from "../../utils/streamAge";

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

  const status = toast
    ? { text: toast.text, cls: toast.level === "err" ? "neg" : toast.level === "ok" ? "pos" : "amber" }
    : apiError
    ? { text: `API ERROR: ${apiError}`, cls: "neg" }
    : activeJob
    ? { text: `JOB ${activeJob.job_id} [${activeJob.kind}] ${activeJob.status.toUpperCase()} ${activeJob.progress}%`, cls: "amber" }
    : { text: wsConnected ? "READY" : "READY · TELEMETRY WS DOWN", cls: wsConnected ? "pos" : "muted" };

  const latCls = lat.medianMs === null ? "muted" : lat.medianMs > 1500 ? "neg" : lat.medianMs > 500 ? "amber" : "";
  return (
    <footer className="term-footer">
      <div className="foot-left">
        <span className={`foot-item ${level === "bad" ? "neg" : level === "warn" ? "amber" : level === "ok" ? "pos" : "muted"}`} title="Age of the last real-time frame">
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
