import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { useTerminalStore } from "../../store/terminalStore";

const EVENT_LABELS: Record<string, string> = {
  fill: "Order fills", order_reject: "Order rejects", error: "Errors (worker died, reconciliation)",
  kill_switch: "Kill-switch trips", token_expiry: "Token expiry / broker auth failure", daily_summary: "Daily summary email",
};

/** SET-06..08: which events email me, to whom, daily summary time, SMTP status and a test send. */
export function AlertsTab() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "alert-config"], queryFn: v1.alertConfig });
  const [events, setEvents] = useState<Record<string, boolean>>({});
  const [recipients, setRecipients] = useState("");
  const [time, setTime] = useState("16:00");
  const [warn, setWarn] = useState(false);
  useEffect(() => {
    if (q.data) { setEvents(q.data.events); setRecipients(q.data.recipients.join(", ")); setTime(q.data.daily_summary_time); }
  }, [q.data]);
  const save = useMutation({
    mutationFn: () => v1.putAlertConfig({ events, recipients: recipients.split(/[,\s]+/).filter(Boolean), daily_summary_time: time }),
    onSuccess: (c) => { qc.setQueryData(["v1", "alert-config"], c); setWarn(false); showToast("Alert settings saved", "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const test = useMutation({
    mutationFn: () => v1.testAlert(),
    onSuccess: () => { showToast("Test email queued (watch the history on F7)", "ok"); void qc.invalidateQueries({ queryKey: ["v1", "alerts"] }); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const c = q.data;
  return (
    <div className="panel">
      <div className="panel-head"><span>EMAIL ALERTS</span>
        {c && <span className={`badge ${c.smtp.configured ? "badge-pos" : "badge-neg"}`}>SMTP {c.smtp.configured ? `OK (${c.smtp.host})` : "NOT CONFIGURED"}</span>}
      </div>
      <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {c && !c.smtp.configured && <div className="mono amber" style={{ fontSize: "var(--fs-chrome)" }}>Set SMTP_USER and SMTP_PASSWORD (a Gmail app password) in .env, then restart.</div>}
        {Object.entries(EVENT_LABELS).map(([k, label]) => (
          <label key={k} className="mono" style={{ fontSize: "var(--fs-chrome)" }}>
            <input type="checkbox" checked={Boolean(events[k])} onChange={(e) => setEvents({ ...events, [k]: e.target.checked })} /> {label}
          </label>
        ))}
        <label style={{ display: "flex", flexDirection: "column", gap: 3 }}><span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>RECIPIENTS (comma-separated, ≤ 10; blank = SMTP_TO from .env)</span>
          <input className="input" value={recipients} onChange={(e) => setRecipients(e.target.value)} placeholder="me@example.com" /></label>
        <label style={{ display: "flex", flexDirection: "column", gap: 3, width: 160 }}><span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>DAILY SUMMARY (IST)</span>
          <input className="input" value={time} onChange={(e) => setTime(e.target.value)} /></label>
        <div className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>Last sent: {c?.last_sent_at ?? "never"}</div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn btn-amber" disabled={save.isPending} onClick={() => (c?.events.kill_switch && !events.kill_switch ? setWarn(true) : save.mutate())}>SAVE</button>
          <button className="btn" disabled={!c?.smtp.configured || test.isPending} onClick={() => test.mutate()}>SEND TEST EMAIL</button>
        </div>
      </div>
      {warn && (
        <TypedConfirm title="DISABLE KILL-SWITCH ALERTS" phrase="DISABLE" actionLabel="SAVE ANYWAY" onConfirm={() => save.mutate()} onCancel={() => setWarn(false)}>
          <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>You will not be emailed when the kill switch trips.</div>
        </TypedConfirm>
      )}
    </div>
  );
}
