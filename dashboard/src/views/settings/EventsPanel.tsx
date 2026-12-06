import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";
import { EVENT_TYPE_LABEL, blankEvent, type EventRow } from "../../utils/eventTypes";
import { eventsDirty, mergeImported, rowProblem } from "../../utils/events";

function EventTableRow({
  r,
  types,
  problem,
  onPatch,
  onDelete,
}: {
  r: EventRow;
  types: string[];
  problem: string | null;
  onPatch: (p: Partial<EventRow>) => void;
  onDelete: () => void;
}) {
  return (
    <tr data-testid="event-row" title={problem ?? undefined}>
      <td><input className="input" aria-label="Event date" type="date" value={r.date} onChange={(e) => onPatch({ date: e.target.value })} /></td>
      <td>
        <select className="input" aria-label="Event type" value={r.type} onChange={(e) => onPatch({ type: e.target.value })}>
          {types.map((t) => <option key={t} value={t}>{EVENT_TYPE_LABEL[t] ?? t}</option>)}
        </select>
      </td>
      <td><input className="input" aria-label="Event description" value={r.label} onChange={(e) => onPatch({ label: e.target.value })} /></td>
      <td><input className="input" aria-label="Event source link" value={r.source} placeholder="https://…" onChange={(e) => onPatch({ source: e.target.value })} /></td>
      <td className="u-ws-nowrap">
        {problem && <span className="neg fs-micro" role="alert">{problem} </span>}
        <button className="btn btn-xs btn-neg" onClick={onDelete} aria-label={`Delete event ${r.date}`}>DEL</button>
      </td>
    </tr>
  );
}

function useEventsMutations(
  rows: EventRow[],
  setRows: (r: EventRow[]) => void,
  csv: string,
  setCsv: (v: string) => void,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const saveM = useMutation({
    mutationFn: () => v1.putEvents(rows),
    onSuccess: (r) => {
      qc.setQueryData(["v1", "events"], r);
      showToast(`Saved ${r.items.length} events`, "ok");
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const importM = useMutation({
    mutationFn: () => v1.parseEvents(csv),
    onSuccess: (r) => {
      setRows(mergeImported(rows, r.items));
      setCsv("");
      showToast(`Imported ${r.items.length} rows — review, then SAVE`, "ok");
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return { saveM, importM };
}

function EventsSaveStatus({ dirty, firstProblem }: { dirty: boolean; firstProblem: string | null }) {
  if (firstProblem) return <span className="mono neg fs-micro">fix: {firstProblem}</span>;
  if (dirty) return <span className="mono amber fs-micro">unsaved changes</span>;
  return null;
}

function EventsActionsBar({
  canAdd,
  dirty,
  firstProblem,
  savePending,
  onAdd,
  onSave,
}: {
  canAdd: boolean;
  dirty: boolean;
  firstProblem: string | null;
  savePending: boolean;
  onAdd: () => void;
  onSave: () => void;
}) {
  const canSave = dirty && !firstProblem && !savePending;
  return (
    <div className="u-d-flex u-gap-8px u-ai-center">
      <button className="btn" data-testid="event-add" disabled={!canAdd} onClick={onAdd}>ADD EVENT</button>
      <button className="btn btn-amber" data-testid="event-save" disabled={!canSave} onClick={onSave}>SAVE CALENDAR</button>
      <EventsSaveStatus dirty={dirty} firstProblem={firstProblem} />
    </div>
  );
}

function EventsCsvImporter({
  csv,
  busy,
  onCsvChange,
  onImport,
}: {
  csv: string;
  busy: boolean;
  onCsvChange: (v: string) => void;
  onImport: () => void;
}) {
  const disabled = !csv.trim() || busy;
  return (
    <>
      <label className="u-d-flex u-fd-column u-gap-3px">
        <span className="muted mono fs-micro">IMPORT CSV (date,label — or date,type,label,source). Adds to the table; nothing is written until SAVE.</span>
        <textarea className="input u-ff-font-mono" data-testid="event-csv" rows={3} value={csv} onChange={(e) => onCsvChange(e.target.value)} />
      </label>
      <div><button className="btn" data-testid="event-import" disabled={disabled} onClick={onImport}>IMPORT</button></div>
    </>
  );
}

function EventsTable({
  rows,
  types,
  problems,
  onPatch,
  onDelete,
}: {
  rows: EventRow[];
  types: string[];
  problems: (string | null)[];
  onPatch: (i: number, p: Partial<EventRow>) => void;
  onDelete: (i: number) => void;
}) {
  return (
    <div className="u-maxh-260px u-ov-auto">
      <table className="term-table">
        <thead><tr><th>DATE (IST)</th><th>TYPE</th><th>DESCRIPTION</th><th>SOURCE LINK</th><th /></tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <EventTableRow
              key={i} r={r} types={types} problem={problems[i]}
              onPatch={(p) => onPatch(i, p)} onDelete={() => onDelete(i)}
            />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function eventsDisplayMeta(data: Awaited<ReturnType<typeof v1.events>> | undefined, rows: EventRow[]) {
  if (!data) {
    return { types: Object.keys(EVENT_TYPE_LABEL), dirty: false, savedLabel: "", usedBy: "" };
  }
  return {
    types: data.types,
    dirty: eventsDirty(data.items, rows),
    savedLabel: `${data.items.length} saved`,
    usedBy: data.used_by.join(" "),
  };
}

function useEventProblems(rows: EventRow[]) {
  const problems = useMemo(() => rows.map((r, i) => rowProblem(r, rows, i)), [rows]);
  return { problems, firstProblem: problems.find(Boolean) ?? null };
}

/** PAR-7: the event calendar (config/events.csv) — dates event-aware strategies skip. Edits write the file and are audited. */
export function EventsPanel() {
  const q = useQuery({ queryKey: ["v1", "events"], queryFn: v1.events });
  const [rows, setRows] = useState<EventRow[]>([]);
  const [csv, setCsv] = useState("");
  const saved = q.data?.items;
  useEffect(() => { if (saved) setRows(saved); }, [saved]);

  const { types, dirty, savedLabel, usedBy } = eventsDisplayMeta(q.data, rows);
  const { problems, firstProblem } = useEventProblems(rows);
  const { saveM, importM } = useEventsMutations(rows, setRows, csv, setCsv);

  return (
    <div className="panel" data-testid="events-panel">
      <div className="panel-head"><span>EVENT CALENDAR</span><span className="muted">{savedLabel}</span></div>
      <div className="panel-body stack-sm">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        <div className="mono muted fs-micro">{usedBy}</div>
        <EventsTable
          rows={rows} types={types} problems={problems}
          onPatch={(i, p) => setRows(rows.map((r, j) => (j === i ? { ...r, ...p } : r)))}
          onDelete={(i) => setRows(rows.filter((_, j) => j !== i))}
        />
        <EventsActionsBar
          canAdd={Boolean(q.data)} dirty={dirty} firstProblem={firstProblem} savePending={saveM.isPending}
          onAdd={() => setRows([...rows, blankEvent()])} onSave={() => saveM.mutate()}
        />
        <EventsCsvImporter csv={csv} busy={importM.isPending} onCsvChange={setCsv} onImport={() => importM.mutate()} />
      </div>
    </div>
  );
}
