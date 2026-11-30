import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { v1, type JobV1 } from "../../api/v1";
import { useTerminalStore } from "../../store/terminalStore";
import { ErrorCard } from "./QueryStates";

/** Jobs table (SYS-03/05/06/07): live progress + cancel/resume/retry. */

const ACTIVE = new Set(["queued", "running"]);

function statusBadge(status: string) {
  const cls =
    status === "completed"
      ? "badge-pos"
      : status === "failed"
        ? "badge-neg"
        : status === "cancelled"
          ? "badge"
          : "badge-amber";
  return <span className={`badge ${cls}`}>{status.toUpperCase()}</span>;
}

export function JobsPanel({ maxHeight = 320 }: { maxHeight?: number }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();

  const jobsQ = useQuery({
    queryKey: ["v1", "jobs"],
    queryFn: () => v1.jobs({ limit: 20 }),
    refetchInterval: (q) => (q.state.data?.items.some((j) => ACTIVE.has(j.status)) ? 1_000 : 5_000),
  });

  const toastErr = (err: unknown) => showToast(String(err instanceof Error ? err.message : err), "err");
  const invalidate = () => qc.invalidateQueries({ queryKey: ["v1", "jobs"] });

  const cancelM = useMutation({
    mutationFn: (id: string) => v1.cancelJob(id),
    onSuccess: () => { showToast("Cancel requested", "ok"); void invalidate(); },
    onError: toastErr,
  });
  const resumeM = useMutation({
    mutationFn: (id: string) => v1.resumeJob(id),
    onSuccess: (r) => { showToast(`Resumed as ${r.job_id}`, "ok"); void invalidate(); },
    onError: toastErr,
  });
  const retryM = useMutation({
    mutationFn: (id: string) => v1.retryJob(id),
    onSuccess: (r) => { showToast(`Retried as ${r.job_id}`, "ok"); void invalidate(); },
    onError: toastErr,
  });

  return (
    <div className="panel-body" style={{ maxHeight, overflowY: "auto" }}>
      {jobsQ.isPending && <div className="mono muted">LOADING…</div>}
      {jobsQ.isError && <ErrorCard err={jobsQ.error} onRetry={() => void jobsQ.refetch()} />}
      {jobsQ.data && jobsQ.data.items.length === 0 && <div className="mono muted">NO JOBS.</div>}
      {jobsQ.data?.items.map((j: JobV1) => (
        <div key={j.job_id} style={{ borderTop: "1px solid var(--border)", padding: "6px 0" }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <span className="mono cyan" style={{ fontSize: "var(--fs-micro)" }}>{j.job_id}</span>
            <span className="mono">{j.kind}</span>
            {statusBadge(j.status)}
            <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>{j.created_at}</span>
            <span style={{ flex: 1 }} />
            {ACTIVE.has(j.status) && (
              <button className="btn btn-xs btn-neg" disabled={cancelM.isPending} onClick={() => cancelM.mutate(j.job_id)}>
                CANCEL
              </button>
            )}
            {j.status === "cancelled" && j.kind === "ingest" && (
              <button className="btn btn-xs btn-amber" disabled={resumeM.isPending} onClick={() => resumeM.mutate(j.job_id)}>
                RESUME
              </button>
            )}
            {j.status === "failed" && (
              <button className="btn btn-xs btn-amber" disabled={retryM.isPending} onClick={() => retryM.mutate(j.job_id)}>
                RETRY
              </button>
            )}
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 4 }}>
            <div style={{ flex: 1, background: "var(--border)", height: 6 }}>
              <div
                style={{
                  width: `${j.progress}%`,
                  height: 6,
                  background: ACTIVE.has(j.status) ? "var(--amber)" : "var(--pos, #00c853)",
                }}
              />
            </div>
            <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>{j.progress}%</span>
          </div>
          {j.error && <div className="mono neg" style={{ fontSize: "var(--fs-micro)" }}>{j.error}</div>}
          {j.logs.length > 0 && (
            <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>{j.logs[j.logs.length - 1]}</div>
          )}
        </div>
      ))}
    </div>
  );
}
