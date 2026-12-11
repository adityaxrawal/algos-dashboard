import { useQuery } from "@tanstack/react-query";
import { v1, type CommandRun, type LedgerRow } from "../../../api/v1";
import { ErrorCard } from "../../../components/terminal/QueryStates";
import { Badge, HCell, Panel } from "../../../components/ui";
import { durationText, runTone } from "../../../utils/commandRun";
import { fmtNum } from "../../../utils/format";
import { fmtIstDateTime } from "../../../utils/istTime";

function secs(a: string | null, b: string | null): string {
  if (!a || !b) return "—";
  return durationText((Date.parse(b) - Date.parse(a)) / 1000);
}

function counters(r: CommandRun): { requests: number; written: number; failed: number; holes: number } | null {
  const rows = r.ledger ?? [];
  if (rows.length) {
    return rows.reduce((t, x) => ({ requests: t.requests + x.requests, written: t.written + x.written, failed: t.failed + x.failed,
      holes: t.holes + x.holes }), { requests: 0, written: 0, failed: 0, holes: 0 });
  }
  return r.summary;
}

function RunsTable({ items, onOpen }: { items: CommandRun[]; onOpen: (id: string) => void }) {
  if (!items.length) return <div className="mono muted fs-micro">No dashboard runs yet.</div>;
  return (
    <div className="table-wrap u-maxh-300px u-ov-auto">
      <table className="term-table" aria-label="Dashboard command runs">
        <thead><tr><th>STARTED (IST)</th><th>COMMAND</th><th>STATE</th><th>EXIT</th><th className="r">REQUESTS</th>
          <th className="r">WRITTEN</th><th className="r">FAILED</th><th className="r">HOLES</th><th>TOOK</th><th /></tr></thead>
        <tbody>{items.map((r) => {
          const c = counters(r);
          return (
            <tr key={r.job_id}>
              <td className="mono">{fmtIstDateTime(r.created_at)}</td>
              <td className="mono">{r.recipe ? `make ${r.command}` : r.command}</td>
              <td><Badge tone={runTone(r.status)}>{r.status.toUpperCase()}</Badge></td>
              <td className="mono">{r.exit_code ?? "—"}</td>
              <td className="mono r">{c ? fmtNum(c.requests, 0) : "—"}</td>
              <td className="mono r">{c ? fmtNum(c.written, 0) : "—"}</td>
              <td className="mono r">{c ? fmtNum(c.failed, 0) : "—"}</td>
              <td className="mono r">{c ? fmtNum(c.holes, 0) : "—"}</td>
              <td className="mono muted">{secs(r.created_at, r.finished_at)}</td>
              <td><button className="btn btn-xs" onClick={() => onOpen(r.job_id)}>OPEN</button></td>
            </tr>
          );
        })}</tbody>
      </table>
    </div>
  );
}

function LedgerTable({ rows }: { rows: LedgerRow[] }) {
  if (!rows.length) return null;
  return (
    <div className="table-wrap u-maxh-240px u-ov-auto">
      <div className="mono amber fs-micro">LEDGER (every origin: terminal, nightly, dashboard)</div>
      <table className="term-table" aria-label="data_runs ledger">
        <thead><tr><th>STARTED (IST)</th><th>EXIT</th><th className="r">REQUESTS</th><th className="r">WRITTEN</th>
          <th className="r">SKIPPED</th><th className="r">FAILED</th><th className="r">HOLES</th><th>TOOK</th></tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.id}>
            <td className="mono">{fmtIstDateTime(r.started_at)}</td>
            <td className="mono">{r.exit_code ?? (r.ended_at ? "—" : "running")}</td>
            <td className="mono r">{fmtNum(r.requests, 0)}</td><td className="mono r">{fmtNum(r.written, 0)}</td>
            <td className="mono r">{fmtNum(r.skipped, 0)}</td><td className="mono r">{fmtNum(r.failed, 0)}</td>
            <td className="mono r">{fmtNum(r.holes, 0)}</td><td className="mono muted">{secs(r.started_at, r.ended_at)}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function Metrics() {
  const q = useQuery({ queryKey: ["v1", "data-metrics", 7], queryFn: () => v1.dataMetrics(7), refetchInterval: 60_000 });
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const m = q.data;
  if (!m) return <div className="mono muted">Loading metrics…</div>;
  return (
    <div className="table-wrap u-maxh-300px u-ov-auto" data-testid="data-metrics">
      <div className="mono muted fs-micro">{m.totals.runs} runs · {m.totals.failed_runs} failed · {fmtNum(m.totals.requests, 0)} requests ·
        {" "}{fmtNum(m.totals.written, 0)} written · {fmtNum(m.totals.failed_items, 0)} failed items</div>
      <table className="term-table" aria-label="Data command metrics, last 7 days">
        <thead><tr><th>COMMAND</th><th className="r">RUNS</th><th className="r">FAILED</th><th className="r">REQUESTS</th>
          <th className="r">WRITTEN</th><th>LAST EXIT</th><th>MEAN</th></tr></thead>
        <tbody>{m.by_command.map((b) => (
          <tr key={b.command}>
            <td className="mono">{b.command}</td><td className="mono r">{b.runs}</td>
            <td className={`mono r${b.failed_runs ? " neg" : ""}`}>{b.failed_runs}</td>
            <td className="mono r">{fmtNum(b.requests, 0)}</td><td className="mono r">{fmtNum(b.written, 0)}</td>
            <td className="mono">{b.last_exit_code ?? "—"}</td>
            <td className="mono muted">{b.avg_seconds === null ? "—" : durationText(b.avg_seconds)}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

/** Bottom: dashboard runs (with their `data_runs` counters), the selected command's ledger, and 7-day metrics. */
export function RunHistory({ command, onOpen }: { command: string | null; onOpen: (id: string) => void }) {
  const q = useQuery({
    queryKey: ["v1", "data-command-runs", command ?? ""],
    queryFn: () => v1.dataCommandRuns({ command: command ?? undefined, limit: 50 }),
    refetchInterval: 5000,
  });
  return (
    <>
      <HCell span={8}>
        <Panel title={command ? `RUN HISTORY · ${command}` : "RUN HISTORY"}>
          {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
          {q.data && <div className="stack-sm"><RunsTable items={q.data.items} onOpen={onOpen} /><LedgerTable rows={q.data.ledger} /></div>}
        </Panel>
      </HCell>
      <HCell span={4}><Panel title="LAST 7 DAYS"><Metrics /></Panel></HCell>
    </>
  );
}
