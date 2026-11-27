import { useState } from "react";
import { TablePanel } from "../components/terminal/TablePanel";
import { useTerminalStore } from "../store/terminalStore";

export function LogsView() {
  const { logs, jobs } = useTerminalStore();
  const [workerFilter, setWorkerFilter] = useState("all");

  const workers = Array.from(new Set(logs.map((l) => l.worker)));
  const filtered = logs
    .filter((l) => workerFilter === "all" || l.worker === workerFilter)
    .slice()
    .reverse();

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <TablePanel
        title={`BACKGROUND JOBS (${jobs.length})`}
        maxHeight={180}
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
                <td className="muted">{j.error || j.logs[j.logs.length - 1] || "—"}</td>
              </tr>
            ))
          )}
        </tbody>
      </TablePanel>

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
        <div className="table-wrap" style={{ maxHeight: 420 }}>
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
    </div>
  );
}
