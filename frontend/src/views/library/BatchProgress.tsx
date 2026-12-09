import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type GateBatch } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, Panel } from "../../components/ui";
import { Loading } from "../../components/ui/States";
import { useTerminalStore } from "../../store/terminalStore";
import { fmtIstTime, istDate } from "../../utils/istTime";
import { batchEta, fmtSeconds, libraryKeys, verdictTone, type Tone } from "./libraryTable";

const OPEN = ["queued", "running", "cancelling"];

/** Ticks once a second while a batch runs, so the ETA counts down between refreshes. */
function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [active]);
  return now;
}

function runTone(status: string, verdict: string | null): Tone {
  if (status === "done") return verdictTone(verdict ?? "");
  if (status === "running" || status === "queued") return "amber";
  if (status === "failed" || status === "refused") return "neg";
  return "muted";
}

function BatchActions({ b }: { b: GateBatch }) {
  const qc = useQueryClient();
  const showToast = useTerminalStore((s) => s.showToast);
  const key = useRef("");
  if (!key.current) key.current = crypto.randomUUID();
  const after = (msg: string) => {
    showToast(msg, "ok");
    void qc.invalidateQueries({ queryKey: ["v1", "library"] });
  };
  const cancel = useMutation({
    mutationFn: () => v1.cancelLibraryBatch(b.batch_id),
    onSuccess: () => after(`Batch ${b.batch_id}: cancelling after the current grid point`),
    onError: (e) => showToast(formatError(e), "err"),
  });
  const resume = useMutation({
    mutationFn: () => v1.resumeLibraryBatch(b.batch_id, key.current),
    onSuccess: () => {
      key.current = crypto.randomUUID();
      after(`Batch ${b.batch_id} resumed — finished runs are kept`);
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const canResume = (b.status === "cancelled" || b.status === "failed") && b.runs.some((r) => ["queued", "cancelled", "running"].includes(r.status));
  return (
    <span className="row-wrap">
      {OPEN.includes(b.status) && (
        <button type="button" className="btn btn-xs btn-neg" disabled={cancel.isPending || b.status === "cancelling"} onClick={() => cancel.mutate()}>
          CANCEL BATCH
        </button>
      )}
      {canResume && (
        <button type="button" className="btn btn-xs btn-amber" disabled={resume.isPending} onClick={() => resume.mutate()}>
          RESUME
        </button>
      )}
    </span>
  );
}

/**
 * M30.2: one gate batch — each run's state, the time left and cancel / resume. Job frames on the shared WebSocket
 * invalidate the library queries (hooks/streamCache.ts); the poll below is the fallback while the batch is open.
 */
export function BatchProgress({
  batchId,
  batches,
  onChoose,
  onOpenRun,
}: {
  batchId: number;
  batches: GateBatch[];
  onChoose: (id: number) => void;
  onOpenRun: (runId: number) => void;
}) {
  const q = useQuery({
    queryKey: libraryKeys.batch(batchId),
    queryFn: () => v1.libraryBatch(batchId),
    refetchInterval: (query) => (query.state.data && !OPEN.includes(query.state.data.status) ? false : 3_000),
  });
  const b = q.data;
  const open = Boolean(b && OPEN.includes(b.status));
  const ids = b?.strategy_ids ?? [];
  const est = useQuery({
    queryKey: libraryKeys.estimate(ids),
    queryFn: () => v1.libraryEstimate(ids),
    enabled: open && ids.length > 0,
    staleTime: Infinity,
    retry: false,
  });
  const now = useNow(open);
  const finished = b ? b.runs.filter((r) => !["queued", "running"].includes(r.status)).length : 0;
  const eta = b && open ? batchEta(b.runs, est.data?.items ?? [], now) : null;
  return (
    <Panel
      title={`GATE BATCH ${batchId}`}
      tone={open ? "warn" : "default"}
      right={
        <span className="row-wrap">
          <label className="mono muted fs-chrome">
            BATCH{" "}
            <select className="select" value={batchId} onChange={(e) => onChoose(Number(e.target.value))} aria-label="Choose a gate batch">
              {(batches.some((x) => x.batch_id === batchId) ? batches : [...(b ? [b] : []), ...batches]).map((x) => (
                <option key={x.batch_id} value={x.batch_id}>
                  {x.batch_id} · {x.status} · {istDate(Date.parse(x.created_at))} {fmtIstTime(x.created_at).slice(0, 5)} IST
                </option>
              ))}
            </select>
          </label>
          {b && <BatchActions b={b} />}
        </span>
      }
    >
      {q.isPending && <Loading />}
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {b && (
        <>
          <div className="mono fs-chrome" role="status" aria-live="polite">
            {b.status.toUpperCase()} · {finished}/{b.runs.length} runs finished
            {open ? ` · ${eta === null ? "time left unknown" : `about ${fmtSeconds(eta)} left`}` : ""}
            {b.requested_by !== "api" ? ` · from ${b.requested_by}` : ""}
            {b.error ? ` · ${b.error}` : ""}
          </div>
          <progress className="u-mt-4px" max={Math.max(b.runs.length, 1)} value={finished} aria-label={`Batch ${batchId} progress`} />
          <div className="table-wrap">
            <table className="term-table" data-testid="batch-runs">
              <thead>
                <tr><th>STRATEGY</th><th>UNDERLYING</th><th>STATUS</th><th>STARTED (IST)</th><th>FINISHED (IST)</th><th>NOTE</th></tr>
              </thead>
              <tbody>
                {b.runs.map((r) => (
                  <tr key={r.id}>
                    <td className="mono cyan">{r.strategy_id}</td>
                    <td className="mono">{r.underlying || "—"}</td>
                    <td>
                      {r.status === "done" ? (
                        <button type="button" className="btn btn-xs" onClick={() => onOpenRun(r.id)} aria-label={`Open gate run ${r.id}`}>
                          <Badge tone={runTone(r.status, r.verdict)}>{r.verdict ?? "DONE"}</Badge>
                        </button>
                      ) : (
                        <Badge tone={runTone(r.status, r.verdict)}>{r.status.toUpperCase()}</Badge>
                      )}
                    </td>
                    <td className="mono muted">{fmtIstTime(r.started_at)}</td>
                    <td className="mono muted">{fmtIstTime(r.finished_at)}</td>
                    <td className="mono muted fs-chrome">{r.error ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Panel>
  );
}
