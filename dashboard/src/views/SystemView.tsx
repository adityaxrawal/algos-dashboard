import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { api } from "../api/client";
import { v1 } from "../api/v1";
import { useTerminalStore } from "../store/terminalStore";
import { ErrorCard } from "../components/terminal/QueryStates";
import { JobsPanel } from "../components/terminal/JobsPanel";
import { HCell, HGrid } from "../components/ui";
import { Loading } from "../components/ui/States";

/**
 * System health & logs (DASHBOARD_SPEC page 12): health strip, RT-01 stream
 * state + system alerts, background jobs, worker (deployment) status and the
 * log tail.
 */

type StatusResp = Awaited<ReturnType<typeof v1.status>>;
type DeploymentItem = Awaited<ReturnType<typeof v1.deployments>>["items"][number];

function StreamBadge({ connected, lastSeq }: { connected: boolean; lastSeq: number }) {
  const cls = connected ? "badge-pos" : "badge-amber";
  const text = connected ? `CONNECTED · SEQ ${lastSeq}` : "RECONNECTING";
  return <span className={`badge ${cls}`}>RT-01 {text}</span>;
}

function SystemHealthKpis({ st }: { st: StatusResp }) {
  const j = st.jobs;
  return (
    <>
      <div className="kpi-box"><div className="kpi-label">SCHEMA</div><div className="kpi-val">v{st.db.schema_version}</div></div>
      <div className="kpi-box"><div className="kpi-label">JOBS Q/R/D/F/C</div><div className="kpi-val">{j.queued}/{j.running}/{j.completed}/{j.failed}/{j.cancelled}</div></div>
      <div className="kpi-box">
        <div className="kpi-label">DHAN</div>
        <div className={`kpi-val ${st.dhan.credentials_configured ? "pos" : "neg"}`}>{st.dhan.credentials_configured ? "CONFIGURED" : "MISSING"}</div>
      </div>
      <div className="kpi-box"><div className="kpi-label">COVERAGE CELLS</div><div className="kpi-val">{st.data.coverage_cells}</div></div>
      <div className="kpi-box"><div className="kpi-label">INSTRUMENTS</div><div className="kpi-val">{st.instruments.rows}</div></div>
      <div className="kpi-box"><div className="kpi-label">VERSION</div><div className="kpi-val fs-chrome">{st.version}</div></div>
    </>
  );
}

type SystemEventItem = ReturnType<typeof useTerminalStore.getState>["systemEvents"][number];

const orStr = (v: string | undefined, d: string) => v || d;

function alertRowMeta(f: SystemEventItem) {
  const payload = (f.data as unknown as { data?: { code?: string; level?: string; message?: string } }).data;
  if (!payload) return { cls: "badge-amber", code: "ALERT", message: "" };
  const cls = payload.level === "critical" ? "badge-neg" : "badge-amber";
  return { cls, code: orStr(payload.code, "ALERT"), message: orStr(payload.message, "") };
}

function SystemAlertRow({ f }: { f: SystemEventItem }) {
  const m = alertRowMeta(f);
  return (
    <div className="u-bt-1px-solid-border u-p-5px-0">
      <div className="u-d-flex u-gap-8px u-ai-center">
        <span className="mono cyan fs-micro">#{f.seq}</span>
        <span className={`badge ${m.cls}`}>{m.code}</span>
        <span className="mono muted fs-micro">{f.ts}</span>
      </div>
      <div className="mono fs-chrome">{m.message}</div>
    </div>
  );
}

function WorkerRow({ d }: { d: DeploymentItem }) {
  return (
    <div className="u-d-flex u-gap-8px u-ai-center u-p-4px-0">
      <span className="mono amber">{d.strategy_id}</span>
      <span className="badge">{d.mode.toUpperCase()}</span>
      <span className={`badge ${d.state === "running" ? "badge-pos" : "badge"}`}>{d.state.toUpperCase()}</span>
      <span className="mono muted fs-micro">{d.last_heartbeat_at ?? "no heartbeat"}</span>
    </div>
  );
}

type RawLogEntry = { ts?: string; level?: string; worker?: string; data?: { msg?: string } };

function logMsgText(l: RawLogEntry) {
  if (l.data?.msg) return l.data.msg;
  return JSON.stringify(l.data ?? l);
}

function logEntryMeta(entry: unknown) {
  const l = entry as RawLogEntry;
  return {
    ts: l.ts ?? "",
    cls: l.level === "error" ? "neg" : "cyan",
    worker: l.worker ?? "system",
    msg: logMsgText(l),
  };
}

function LogTailEntry({ entry }: { entry: unknown }) {
  const m = logEntryMeta(entry);
  return (
    <div className="mono u-fs-micro u-p-2px-0">
      <span className="muted">{m.ts}</span>{" "}
      <span className={m.cls}>[{m.worker}]</span>{" "}
      {m.msg}
    </div>
  );
}

function LogTailList({ items }: { items: unknown[] }) {
  if (items.length === 0) return <div className="mono muted">NO LOG ENTRIES.</div>;
  return <>{items.map((l, i) => <LogTailEntry key={i} entry={l} />)}</>;
}

function LogTailBody({ logsQ }: { logsQ: { isPending: boolean; isError: boolean; error: unknown; data?: unknown[]; refetch: () => Promise<unknown> } }) {
  if (logsQ.isPending) return <Loading />;
  if (logsQ.isError) return <ErrorCard err={logsQ.error} onRetry={() => void logsQ.refetch()} />;
  return <LogTailList items={logsQ.data ?? []} />;
}

function LogTailPanel({ logsQ }: { logsQ: { isPending: boolean; isError: boolean; error: unknown; data?: unknown[]; refetch: () => Promise<unknown> } }) {
  return (
    <div className="panel">
      <div className="panel-head">
        <span>LOG TAIL</span>
        <button className="btn btn-xs" onClick={() => void logsQ.refetch()}><RefreshCw size={11} /></button>
      </div>
      <div className="panel-body u-maxh-260px u-ovy-auto">
        <LogTailBody logsQ={logsQ} />
      </div>
    </div>
  );
}

function SystemHealthBody({ statusQ }: { statusQ: { isPending: boolean; isError: boolean; error: unknown; data?: StatusResp; refetch: () => Promise<unknown> } }) {
  if (statusQ.isPending) return <Loading />;
  if (statusQ.isError) return <ErrorCard err={statusQ.error} onRetry={() => void statusQ.refetch()} />;
  return statusQ.data ? <SystemHealthKpis st={statusQ.data} /> : null;
}

function WorkersList({ items }: { items: DeploymentItem[] }) {
  if (items.length === 0) return <div className="mono muted">NO DEPLOYMENTS — create one on F1.</div>;
  return <>{items.map((d) => <WorkerRow key={d.deployment_id} d={d} />)}</>;
}

function WorkersBody({ deploymentsQ }: { deploymentsQ: { isPending: boolean; isError: boolean; error: unknown; data?: { items: DeploymentItem[] }; refetch: () => Promise<unknown> } }) {
  if (deploymentsQ.isPending) return <Loading />;
  if (deploymentsQ.isError) return <ErrorCard err={deploymentsQ.error} onRetry={() => void deploymentsQ.refetch()} />;
  if (!deploymentsQ.data) return null;
  return <WorkersList items={deploymentsQ.data.items} />;
}

function SystemAlertsBody({ systemEvents }: { systemEvents: SystemEventItem[] }) {
  if (systemEvents.length === 0) return <div className="mono muted">NO ALERTS ON THE STREAM.</div>;
  return <>{systemEvents.map((f) => <SystemAlertRow key={`${f.seq}-${f.ts}`} f={f} />)}</>;
}

export function SystemView() {
  const connected = useTerminalStore((st) => st.streamConnected);
  const lastSeq = useTerminalStore((st) => st.streamSeq);
  const systemEvents = useTerminalStore((st) => st.systemEvents);

  const statusQ = useQuery({ queryKey: ["v1", "status"], queryFn: v1.status, refetchInterval: 15_000 });
  const deploymentsQ = useQuery({ queryKey: ["v1", "deployments"], queryFn: () => v1.deployments({ limit: 50 }), refetchInterval: 30_000 });
  const logsQ = useQuery({ queryKey: ["legacy", "logs"], queryFn: () => api.logs("all", 60), refetchInterval: 5_000 });

  return (
    <HGrid>
      <HCell span={12}>
        <div className="panel">
          <div className="panel-head">
            <span>SYSTEM HEALTH</span>
            <div className="row">
              <StreamBadge connected={connected} lastSeq={lastSeq} />
              <button className="btn btn-xs" onClick={() => void statusQ.refetch()}><RefreshCw size={11} /></button>
            </div>
          </div>
          <div className="panel-body u-d-flex u-gap-8px u-fw-wrap">
            <SystemHealthBody statusQ={statusQ} />
          </div>
        </div>
      </HCell>
      <HCell span={7}>
        <div className="panel">
          <div className="panel-head">
            <span>SYSTEM ALERTS (RT-01)</span>
            <span className="muted mono fs-micro">{systemEvents.length}</span>
          </div>
          <div className="panel-body u-maxh-240px u-ovy-auto">
            <SystemAlertsBody systemEvents={systemEvents} />
          </div>
        </div>
      </HCell>
      <HCell span={5}>
        <div className="panel">
          <div className="panel-head">
            <span>WORKERS</span>
            <button className="btn btn-xs" onClick={() => void deploymentsQ.refetch()}><RefreshCw size={11} /></button>
          </div>
          <div className="panel-body u-maxh-240px u-ovy-auto">
            <WorkersBody deploymentsQ={deploymentsQ} />
          </div>
        </div>
      </HCell>
      <HCell span={6}>
        <div className="panel">
          <div className="panel-head"><span>BACKGROUND JOBS</span></div>
          <JobsPanel maxHeight={260} />
        </div>
      </HCell>
      <HCell span={6}><LogTailPanel logsQ={logsQ} /></HCell>
    </HGrid>
  );
}
