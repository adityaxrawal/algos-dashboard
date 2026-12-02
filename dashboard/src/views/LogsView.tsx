import { useState } from "react";
import { TablePanel } from "../components/terminal/TablePanel";
import { HCell, HGrid } from "../components/ui";
import { useTerminalStore } from "../store/terminalStore";
import { AlertHistory } from "./logs/AlertHistory";
import { ReportPanel } from "./logs/ReportPanel";

const SEVERITY_BADGE: Record<string, string> = {
  critical: "badge-neg",
  error: "badge-neg",
  warning: "badge-live",
  info: "badge-muted",
};

export function LogsView() {
  const logs = useTerminalStore((s) => s.logs);
  const jobs = useTerminalStore((s) => s.jobs);
  const durableEvents = useTerminalStore((s) => s.durableEvents);
  const [workerFilter, setWorkerFilter] = useState("all");

  const workers = Array.from(new Set(logs.map((l) => l.worker)));
  const filtered = logs
    .filter((l) => workerFilter === "all" || l.worker === workerFilter)
    .slice()
    .reverse();

  // GET /api/events — persisted event log (kill-switch activations today), newest first.
  const events = durableEvents.slice().reverse();

  return (
    <HGrid>
      <HCell span={8}>
      <TablePanel
        title={`BACKGROUND JOBS (${jobs.length})`}
        columns={["ID", "KIND", "STATUS", { label: "PROGRESS", align: "r" }, "CREATED", "DETAIL"]}
      >
        <tbody>
          {jobs.length === 0 ? (
            <tr><td colSpan={6} className="c muted">NO BACKGROUND JOBS</td></tr>
          ) : (
            jobs.map((j) => (
              <tr key={j.job_id}>
                <td className="cyan">{j.job_id}</td>
                <td className="amber">{j.kind}</td>
                <td>
                  <span className={`badge ${j.status === "completed" ? "badge-pos" : j.status === "failed" ? "badge-neg" : "badge-cyan"}`}>
                    {j.status}
                  </span>
                </td>
                <td className="r">{j.progress}%</td>
                <td className="muted">{j.created_at}</td>
                <td className="muted">
                  {j.error ? (j.error_code ? `[${j.error_code}] ${j.error}` : j.error) : j.logs[j.logs.length - 1] || "—"}
                </td>
              </tr>
            ))
          )}
        </tbody>
      </TablePanel>

      {/* GET /api/events — persisted durable event timeline */}
      <TablePanel
        title={`DURABLE EVENT LOG (${events.length})`}
        headerRight={<span className="muted hide-sm">events table · kill-switch &amp; system events</span>}
        columns={[
          { label: "ID", align: "r" },
          "TS (UTC)",
          "TYPE",
          "SEVERITY",
          "RUN",
          "PAYLOAD",
        ]}
      >
        <tbody>
          {events.length === 0 ? (
            <tr><td colSpan={6} className="c muted">NO PERSISTED EVENTS</td></tr>
          ) : (
            events.map((ev) => (
              <tr key={ev.event_id}>
                <td className="r muted">{ev.event_id}</td>
                <td className="muted">{ev.ts_utc}</td>
                <td className="cyan">{ev.event_type}</td>
                <td>
                  <span className={`badge ${SEVERITY_BADGE[ev.severity] ?? "badge-muted"}`}>{ev.severity}</span>
                </td>
                <td className="muted">{ev.run_id ?? "—"}</td>
                <td className="mono">{JSON.stringify(ev.payload)}</td>
              </tr>
            ))
          )}
        </tbody>
      </TablePanel>
      </HCell>
      <HCell span={4}><ReportPanel /></HCell>

      <HCell span={7}>
      <div className="panel">
        <div className="panel-head">
          <span>LIVE WORKER TELEMETRY &amp; ALERT STREAM</span>
          <select className="select" value={workerFilter} onChange={(e) => setWorkerFilter(e.target.value)}>
            <option value="all">ALL WORKERS</option>
            {workers.map((w) => (
              <option key={w} value={w}>{w}</option>
            ))}
          </select>
        </div>
        <div className="table-wrap">
          <table className="term-table">
            <thead>
              <tr>
                <th>TS</th>
                <th>WORKER</th>
                <th>TYPE</th>
                <th>LEVEL</th>
                <th>PAYLOAD</th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr><td colSpan={5} className="c muted">AWAITING EVENTS</td></tr>
              ) : (
                filtered.map((ev, i) => (
                  <tr key={i}>
                    <td className="muted">{ev.ts}</td>
                    <td className="amber">{ev.worker}</td>
                    <td className="cyan">{ev.type}</td>
                    <td>
                      <span className={`badge ${ev.level === "error" ? "badge-neg" : ev.level === "warning" ? "badge-live" : "badge-muted"}`}>
                        {ev.level}
                      </span>
                    </td>
                    <td className="mono">{JSON.stringify(ev.data)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
      </HCell>
      <HCell span={5}><AlertHistory /></HCell>
    </HGrid>
  );
}
