import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";
import { EVENT_TYPE_LABEL, blankEvent, eventsDirty, mergeImported, rowProblem, type EventRow } from "../../utils/events";

/** PAR-7: the event calendar (config/events.csv) — dates event-aware strategies skip. Edits write the file and are audited. */
export function EventsPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "events"], queryFn: v1.events });
  const [rows, setRows] = useState<EventRow[]>([]);
  const [csv, setCsv] = useState("");
  const saved = q.data?.items;
  useEffect(() => { if (saved) setRows(saved); }, [saved]);
  const types = q.data?.types ?? Object.keys(EVENT_TYPE_LABEL);
  const dirty = saved ? eventsDirty(saved, rows) : false;
  const problems = useMemo(() => rows.map((r, i) => rowProblem(r, rows, i)), [rows]);
  const firstProblem = problems.find(Boolean) ?? null;
  const patch = (i: number, p: Partial<EventRow>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...p } : r)));

  const saveM = useMutation({
    mutationFn: () => v1.putEvents(rows),
    onSuccess: (r) => { qc.setQueryData(["v1", "events"], r); showToast(`Saved ${r.items.length} events`, "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const importM = useMutation({
    mutationFn: () => v1.parseEvents(csv),
    onSuccess: (r) => { setRows(mergeImported(rows, r.items)); setCsv(""); showToast(`Imported ${r.items.length} rows — review, then SAVE`, "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });

  return (
    <div className="panel" data-testid="events-panel">
      <div className="panel-head"><span>EVENT CALENDAR</span><span className="muted">{q.data ? `${q.data.items.length} saved` : ""}</span></div>
      <div className="panel-body stack-sm">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        <div className="mono muted fs-micro">{q.data?.used_by.join(" ")}</div>
        <div className="u-maxh-260px u-ov-auto">
          <table className="term-table">
            <thead><tr><th>DATE (IST)</th><th>TYPE</th><th>DESCRIPTION</th><th>SOURCE LINK</th><th /></tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i} data-testid="event-row" title={problems[i] ?? undefined}>
                  <td><input className="input" aria-label="Event date" type="date" value={r.date} onChange={(e) => patch(i, { date: e.target.value })} /></td>
                  <td><select className="input" aria-label="Event type" value={r.type} onChange={(e) => patch(i, { type: e.target.value })}>
                    {types.map((t) => <option key={t} value={t}>{EVENT_TYPE_LABEL[t] ?? t}</option>)}</select></td>
                  <td><input className="input" aria-label="Event description" value={r.label} onChange={(e) => patch(i, { label: e.target.value })} /></td>
                  <td><input className="input" aria-label="Event source link" value={r.source} placeholder="https://…" onChange={(e) => patch(i, { source: e.target.value })} /></td>
                  <td className="u-ws-nowrap">{problems[i] && <span className="neg fs-micro" role="alert">{problems[i]} </span>}
                    <button className="btn btn-xs btn-neg" onClick={() => setRows(rows.filter((_, j) => j !== i))} aria-label={`Delete event ${r.date}`}>DEL</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="u-d-flex u-gap-8px u-ai-center">
          <button className="btn" data-testid="event-add" disabled={!q.data} onClick={() => setRows([...rows, blankEvent()])}>ADD EVENT</button>
          <button className="btn btn-amber" data-testid="event-save" disabled={!dirty || Boolean(firstProblem) || saveM.isPending} onClick={() => saveM.mutate()}>SAVE CALENDAR</button>
          {dirty && !firstProblem && <span className="mono amber fs-micro">unsaved changes</span>}
          {firstProblem && <span className="mono neg fs-micro">fix: {firstProblem}</span>}
        </div>
        <label className="u-d-flex u-fd-column u-gap-3px"><span className="muted mono fs-micro">IMPORT CSV (date,label — or date,type,label,source). Adds to the table; nothing is written until SAVE.</span>
          <textarea className="input u-ff-font-mono" data-testid="event-csv" rows={3} value={csv} onChange={(e) => setCsv(e.target.value)} /></label>
        <div><button className="btn" data-testid="event-import" disabled={!csv.trim() || importM.isPending} onClick={() => importM.mutate()}>IMPORT</button></div>
      </div>
    </div>
  );
}
