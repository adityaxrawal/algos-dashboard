import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { api } from "../api/client";
import { v1 } from "../api/v1";
import { useTerminalStore } from "../store/terminalStore";
import { ErrorCard } from "../components/terminal/QueryStates";
import { JobsPanel } from "../components/terminal/JobsPanel";

/**
 * System health & logs (DASHBOARD_SPEC page 12): health strip, RT-01 stream
 * state + system alerts, background jobs, worker (deployment) status and the
 * log tail.
 */

export function SystemView() {
  const connected = useTerminalStore((st) => st.streamConnected);
  const lastSeq = useTerminalStore((st) => st.streamSeq);
  const systemEvents = useTerminalStore((st) => st.systemEvents);
  const stream = { connected, lastSeq, systemEvents, reconnecting: !connected };

  const statusQ = useQuery({
    queryKey: ["v1", "status"],
    queryFn: v1.status,
    refetchInterval: 15_000,
  });
  const deploymentsQ = useQuery({
    queryKey: ["v1", "deployments"],
    queryFn: () => v1.deployments({ limit: 50 }),
    refetchInterval: 30_000,
  });
  const logsQ = useQuery({
    queryKey: ["legacy", "logs"],
    queryFn: () => api.logs("all", 60),
    refetchInterval: 5_000,
  });

  const st = statusQ.data;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {/* health strip */}
      <div className="panel">
        <div className="panel-head">
          <span>SYSTEM HEALTH</span>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <span className={`badge ${stream.connected ? "badge-pos" : stream.reconnecting ? "badge-amber" : "badge-neg"}`}>
              RT-01 {stream.connected ? `CONNECTED · SEQ ${stream.lastSeq}` : stream.reconnecting ? "RECONNECTING" : "DISCONNECTED"}
            </span>
            <button className="btn btn-xs" onClick={() => void statusQ.refetch()}>
              <RefreshCw size={11} />
            </button>
          </div>
        </div>
        <div className="panel-body" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {statusQ.isPending && <div className="mono muted">LOADING…</div>}
          {statusQ.isError && <ErrorCard err={statusQ.error} onRetry={() => void statusQ.refetch()} />}
          {st && (
            <>
              <div className="kpi-box">
                <div className="kpi-label">SCHEMA</div>
                <div className="kpi-val">v{st.db.schema_version}</div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">JOBS Q/R/D/F/C</div>
                <div className="kpi-val">
                  {st.jobs.queued}/{st.jobs.running}/{st.jobs.completed}/{st.jobs.failed}/{st.jobs.cancelled}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">DHAN</div>
                <div className={`kpi-val ${st.dhan.credentials_configured ? "pos" : "neg"}`}>
                  {st.dhan.credentials_configured ? "CONFIGURED" : "MISSING"}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">COVERAGE CELLS</div>
                <div className="kpi-val">{st.data.coverage_cells}</div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">INSTRUMENTS</div>
                <div className="kpi-val">{st.instruments.rows}</div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">VERSION</div>
                <div className="kpi-val" style={{ fontSize: "var(--fs-chrome)" }}>{st.version}</div>
              </div>
            </>
          )}
        </div>
      </div>

      <div className="grid-2">
        {/* RT-01 system alerts */}
        <div className="panel">
          <div className="panel-head">
            <span>SYSTEM ALERTS (RT-01)</span>
            <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{stream.systemEvents.length}</span>
          </div>
          <div className="panel-body" style={{ maxHeight: 240, overflowY: "auto" }}>
            {stream.systemEvents.length === 0 && (
              <div className="mono muted">NO ALERTS ON THE STREAM.</div>
            )}
            {stream.systemEvents.map((f) => {
              const d = f.data as unknown as { data?: { code?: string; level?: string; message?: string } };
              const payload = d.data ?? {};
              return (
                <div key={`${f.seq}-${f.ts}`} style={{ borderTop: "1px solid var(--border)", padding: "5px 0" }}>
                  <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                    <span className="mono cyan" style={{ fontSize: "var(--fs-micro)" }}>#{f.seq}</span>
                    <span className={`badge ${payload.level === "critical" ? "badge-neg" : "badge-amber"}`}>
                      {payload.code ?? "ALERT"}
                    </span>
                    <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>{f.ts}</span>
                  </div>
                  <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>{payload.message ?? ""}</div>
                </div>
              );
            })}
          </div>
        </div>

        {/* workers */}
        <div className="panel">
          <div className="panel-head">
            <span>WORKERS</span>
            <button className="btn btn-xs" onClick={() => void deploymentsQ.refetch()}><RefreshCw size={11} /></button>
          </div>
          <div className="panel-body" style={{ maxHeight: 240, overflowY: "auto" }}>
            {deploymentsQ.isPending && <div className="mono muted">LOADING…</div>}
            {deploymentsQ.isError && <ErrorCard err={deploymentsQ.error} onRetry={() => void deploymentsQ.refetch()} />}
            {deploymentsQ.data && deploymentsQ.data.items.length === 0 && (
              <div className="mono muted">NO DEPLOYMENTS — create one on F1.</div>
            )}
            {deploymentsQ.data?.items.map((d) => (
              <div key={d.deployment_id} style={{ display: "flex", gap: 8, alignItems: "center", padding: "4px 0" }}>
                <span className="mono amber">{d.strategy_id}</span>
                <span className="badge">{d.mode.toUpperCase()}</span>
                <span className={`badge ${d.state === "running" ? "badge-pos" : "badge"}`}>{d.state.toUpperCase()}</span>
                <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>{d.last_heartbeat_at ?? "no heartbeat"}</span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* jobs */}
      <div className="panel">
        <div className="panel-head"><span>BACKGROUND JOBS</span></div>
        <JobsPanel maxHeight={260} />
      </div>

      {/* logs */}
      <div className="panel">
        <div className="panel-head">
          <span>LOG TAIL</span>
          <button className="btn btn-xs" onClick={() => void logsQ.refetch()}><RefreshCw size={11} /></button>
        </div>
        <div className="panel-body" style={{ maxHeight: 260, overflowY: "auto" }}>
          {logsQ.isPending && <div className="mono muted">LOADING…</div>}
          {logsQ.isError && <ErrorCard err={logsQ.error} onRetry={() => void logsQ.refetch()} />}
          {logsQ.data && logsQ.data.length === 0 && <div className="mono muted">NO LOG ENTRIES.</div>}
          {logsQ.data?.map((l, i) => (
            <div key={i} className="mono" style={{ fontSize: "var(--fs-micro)", padding: "2px 0" }}>
              <span className="muted">{(l as { ts?: string }).ts ?? ""}</span>{" "}
              <span className={(l as { level?: string }).level === "error" ? "neg" : "cyan"}>
                [{(l as { worker?: string }).worker ?? "system"}]
              </span>{" "}
              {(l as { data?: { msg?: string } }).data?.msg ?? JSON.stringify((l as { data?: unknown }).data ?? l)}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
