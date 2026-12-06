import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { DataTable } from "../../components/ui/DataTable";
import { useUrlState } from "../../hooks/useUrlState";

const ALERT_STATUS_BADGE: Record<string, string> = { SENT: "badge-pos", FAILED: "badge-neg" };

type AlertItem = Awaited<ReturnType<typeof v1.alerts>>["items"][number];

function AlertRow({ a }: { a: AlertItem }) {
  return (
    <tr>
      <td className="mono muted">{a.created_at.slice(0, 19).replace("T", " ")}</td>
      <td className={`mono ${a.severity === "error" ? "neg" : ""}`}>{a.severity}</td>
      <td className="mono">{a.subject}</td>
      <td><span className={`badge ${ALERT_STATUS_BADGE[a.status] ?? "badge-amber"}`}>{a.status}</span></td>
      <td className="mono r">{a.attempts}</td>
      <td className="mono muted">{a.last_error ?? ""}</td>
    </tr>
  );
}

/** ALR-01: durable alert history (sent / failed / pending) with attempts and the last SMTP error. */
export function AlertHistory() {
  const [status, setStatus] = useUrlState("astatus");
  const [severity, setSeverity] = useUrlState("asev");
  const q = useQuery({
    queryKey: ["v1", "alerts", status, severity],
    queryFn: () => v1.alerts({ status: status || undefined, severity: severity || undefined, limit: 100 }),
    refetchInterval: 15_000,
    placeholderData: keepPreviousData, // changing a filter keeps the old rows on screen instead of collapsing the panel
  });
  const rows = q.data?.items ?? [];
  return (
    <div className="panel">
      <div className="panel-head">
        <span>ALERT HISTORY (EMAIL OUTBOX)</span>
        <div className="u-d-flex u-gap-6px">
          <select className="select" aria-label="alert status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">ANY STATUS</option><option value="PENDING">PENDING</option><option value="SENT">SENT</option><option value="FAILED">FAILED</option>
          </select>
          <select className="select" aria-label="alert severity" value={severity} onChange={(e) => setSeverity(e.target.value)}>
            <option value="">ANY SEVERITY</option><option value="info">INFO</option><option value="error">ERROR</option>
          </select>
        </div>
      </div>
      <div className="panel-body u-ov-auto u-maxh-280px">
        <DataTable
          query={q}
          items={q.isSuccess ? rows : undefined}
          emptyText="NO ALERTS YET."
          headers={["TIME", "SEVERITY", "SUBJECT", "STATUS", "ATTEMPTS", "ERROR"]}
          renderRow={(a) => <AlertRow key={a.alert_id} a={a} />}
        />
      </div>
    </div>
  );
}
