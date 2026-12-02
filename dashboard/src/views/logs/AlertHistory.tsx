import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useUrlState } from "../../hooks/useUrlState";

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
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {q.isSuccess && rows.length === 0 && <div className="mono muted">NO ALERTS YET.</div>}
        {rows.length > 0 && (
          <table className="term-table">
            <thead><tr><th>TIME</th><th>SEVERITY</th><th>SUBJECT</th><th>STATUS</th><th>ATTEMPTS</th><th>ERROR</th></tr></thead>
            <tbody>
              {rows.map((a) => (
                <tr key={a.alert_id}>
                  <td className="mono muted">{a.created_at.slice(0, 19).replace("T", " ")}</td>
                  <td className={`mono ${a.severity === "error" ? "neg" : ""}`}>{a.severity}</td>
                  <td className="mono">{a.subject}</td>
                  <td><span className={`badge ${a.status === "SENT" ? "badge-pos" : a.status === "FAILED" ? "badge-neg" : "badge-amber"}`}>{a.status}</span></td>
                  <td className="mono r">{a.attempts}</td>
                  <td className="mono muted">{a.last_error ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
