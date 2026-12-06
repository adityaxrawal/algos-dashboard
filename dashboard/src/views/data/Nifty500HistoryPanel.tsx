import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Loading } from "../../components/ui/States";

type NiftyHistoryData = NonNullable<Awaited<ReturnType<typeof v1.nifty500History>>>;

function CorrectionsTable({ corrections }: { corrections: NiftyHistoryData["corrections"] }) {
  if (corrections.length === 0) return null;
  return (
    <div className="u-maxh-160px u-ovy-auto">
      <table className="term-table">
        <thead><tr>{Object.keys(corrections[0]).map((k) => <th key={k}>{k.toUpperCase()}</th>)}</tr></thead>
        <tbody>
          {corrections.slice(0, 25).map((r, i) => (
            <tr key={i}>{Object.values(r).map((v, j) => <td key={j} className="mono">{v}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Nifty500Body({ d }: { d: NiftyHistoryData }) {
  return (
    <>
      <div className="mono fs-chrome">
        Members on <b>{d.as_of}</b>: <b>{d.members.length}</b> · Corrections: {d.corrections.length} · Open conflicts: {d.conflicts.length}
      </div>
      {d.conflicts.length > 0 && (
        <div className="stack">
          {d.conflicts.map((c) => (
            <div key={c.symbol} className="mono amber fs-micro">⚠ <b>{c.symbol}</b>: {c.note}</div>
          ))}
        </div>
      )}
      {d.members.length > 0 && (
        <div className="mono muted fs-micro u-maxh-120px u-ovy-auto">{d.members.join(", ")}</div>
      )}
      <CorrectionsTable corrections={d.corrections} />
    </>
  );
}

/** Read-only NIFTY 500 membership history (MIS-6): members on a date, change log, corrections, open conflicts. */
export function Nifty500HistoryPanel() {
  const [date, setDate] = useState("");
  const q = useQuery({
    queryKey: ["v1", "nifty500-history", date],
    queryFn: () => v1.nifty500History(date || undefined),
  });
  return (
    <div className="panel" data-testid="nifty500-history">
      <div className="panel-head">
        <span>NIFTY 500 MEMBERSHIP HISTORY</span>
        <label className="u-d-flex u-ai-center u-gap-6px">
          <span className="muted mono fs-micro">AS OF</span>
          <input className="input" type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </label>
      </div>
      <div className="panel-body stack">
        {q.isPending && <Loading />}
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {q.data && <Nifty500Body d={q.data} />}
      </div>
    </div>
  );
}
