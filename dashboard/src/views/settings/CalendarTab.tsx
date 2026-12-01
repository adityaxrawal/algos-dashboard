import { useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";

/** Read-only NSE holiday calendar slice (from data/calendar) + the fixed IST timezone. */
export function CalendarTab() {
  const q = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });
  return (
    <div className="panel">
      <div className="panel-head"><span>NSE HOLIDAYS (NEXT 120 DAYS)</span><span className="muted">{q.data?.calendar.timezone ?? ""}</span></div>
      <div className="panel-body">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {q.data?.calendar.upcoming_holidays.length === 0 && <div className="mono muted">NO HOLIDAYS IN THE WINDOW.</div>}
        {q.data?.calendar.upcoming_holidays.map((h) => (
          <div key={h.date} className="mono" style={{ fontSize: "var(--fs-chrome)" }}><span className="amber">{h.date}</span> {h.name}</div>
        ))}
      </div>
    </div>
  );
}
