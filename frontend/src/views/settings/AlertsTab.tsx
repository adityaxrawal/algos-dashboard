import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { useTerminalStore } from "../../store/terminalStore";

const EVENT_LABELS: Record<string, string> = {
  fill: "Order fills", order_reject: "Order rejects", error: "Errors (worker died, reconciliation)",
  kill_switch: "Kill-switch trips", token_expiry: "Token expiry / broker auth failure",
  data_health: "Stale or failed data (a dataset 2+ trading days behind, nightly job failed)", daily_summary: "Daily summary email",
};

function SmtpBadge({ smtp }: { smtp: { configured: boolean; host: string } | undefined }) {
  if (!smtp) return null;
  return (
    <span className={`badge ${smtp.configured ? "badge-pos" : "badge-neg"}`}>
      SMTP {smtp.configured ? `OK (${smtp.host})` : "NOT CONFIGURED"}
    </span>
  );
}

function useAlertConfigMutations(
  events: Record<string, boolean>,
  recipients: string,
  time: string,
  setWarn: (v: boolean) => void,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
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
  return { save, test };
}

function SmtpUnconfiguredBanner({ configured }: { configured: boolean | undefined }) {
  if (configured !== false) return null;
  return <div className="mono amber fs-chrome">Set SMTP_USER and SMTP_PASSWORD (a Gmail app password) in .env, then restart.</div>;
}

function DisableKillSwitchAlertConfirm({
  open,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  if (!open) return null;
  return (
    <TypedConfirm title="DISABLE KILL-SWITCH ALERTS" phrase="DISABLE" actionLabel="SAVE ANYWAY" onConfirm={onConfirm} onCancel={onCancel}>
      <div className="mono fs-chrome">You will not be emailed when the kill switch trips.</div>
    </TypedConfirm>
  );
}

function useAlertConfigForm() {
  const q = useQuery({ queryKey: ["v1", "alert-config"], queryFn: v1.alertConfig });
  const [events, setEvents] = useState<Record<string, boolean>>({});
  const [recipients, setRecipients] = useState("");
  const [time, setTime] = useState("16:00");
  const [warn, setWarn] = useState(false);
  useEffect(() => {
    if (!q.data) return;
    setEvents(q.data.events);
    setRecipients(q.data.recipients.join(", "));
    setTime(q.data.daily_summary_time);
  }, [q.data]);
  return { q, events, setEvents, recipients, setRecipients, time, setTime, warn, setWarn };
}

function alertMeta(
  c: Awaited<ReturnType<typeof v1.alertConfig>> | undefined,
  events: Record<string, boolean>,
) {
  if (!c) return { smtpOk: false, disablingKill: false, lastSent: "never" };
  return {
    smtpOk: c.smtp.configured,
    disablingKill: Boolean(c.events.kill_switch) && !events.kill_switch,
    lastSent: c.last_sent_at ?? "never",
  };
}

/** SET-06..08: which events email me, to whom, daily summary time, SMTP status and a test send. */
export function AlertsTab() {
  const { q, events, setEvents, recipients, setRecipients, time, setTime, warn, setWarn } = useAlertConfigForm();
  const { save, test } = useAlertConfigMutations(events, recipients, time, setWarn);
  const c = q.data;
  const { smtpOk, disablingKill, lastSent } = alertMeta(c, events);
  const onSaveClick = () => (disablingKill ? setWarn(true) : save.mutate());
  return (
    <div className="panel">
      <div className="panel-head"><span>EMAIL ALERTS</span><SmtpBadge smtp={c?.smtp} /></div>
      <div className="panel-body u-d-flex u-fd-column u-gap-8px">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        <SmtpUnconfiguredBanner configured={c?.smtp.configured} />
        {Object.entries(EVENT_LABELS).map(([k, label]) => (
          <label key={k} className="mono fs-chrome">
            <input type="checkbox" checked={Boolean(events[k])} onChange={(e) => setEvents({ ...events, [k]: e.target.checked })} /> {label}
          </label>
        ))}
        <label className="u-d-flex u-fd-column u-gap-3px">
          <span className="muted mono fs-micro">RECIPIENTS (comma-separated, ≤ 10; blank = SMTP_TO from .env)</span>
          <input className="input" value={recipients} onChange={(e) => setRecipients(e.target.value)} placeholder="me@example.com" />
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px u-w-160px">
          <span className="muted mono fs-micro">DAILY SUMMARY (IST)</span>
          <input className="input" value={time} onChange={(e) => setTime(e.target.value)} />
        </label>
        <div className="muted mono fs-micro">Last sent: {lastSent}</div>
        <div className="u-d-flex u-gap-8px">
          <button className="btn btn-amber" disabled={save.isPending} onClick={onSaveClick}>SAVE</button>
          <button className="btn" disabled={!smtpOk || test.isPending} onClick={() => test.mutate()}>SEND TEST EMAIL</button>
        </div>
      </div>
      <DisableKillSwitchAlertConfirm open={warn} onConfirm={() => save.mutate()} onCancel={() => setWarn(false)} />
    </div>
  );
}
