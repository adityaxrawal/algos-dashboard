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

interface JobActionProps {
  j: JobV1;
  onCancel: (id: string) => void;
  onResume: (id: string) => void;
  onRetry: (id: string) => void;
  cancelPending: boolean;
  resumePending: boolean;
  retryPending: boolean;
}

const isResumableIngest = (j: JobV1) => j.status === "cancelled" && j.kind === "ingest";

function getJobActionConfig(p: JobActionProps) {
  if (ACTIVE.has(p.j.status)) {
    return { cls: "btn-neg", disabled: p.cancelPending, onClick: () => p.onCancel(p.j.job_id), label: "CANCEL" };
  }
  if (isResumableIngest(p.j)) {
    return { cls: "btn-amber", disabled: p.resumePending, onClick: () => p.onResume(p.j.job_id), label: "RESUME" };
  }
  if (p.j.status === "failed") {
    return { cls: "btn-amber", disabled: p.retryPending, onClick: () => p.onRetry(p.j.job_id), label: "RETRY" };
  }
  return null;
}

function JobActions(props: JobActionProps) {
  const cfg = getJobActionConfig(props);
  if (!cfg) return null;
  return (
    <button className={`btn btn-xs ${cfg.cls}`} disabled={cfg.disabled} onClick={cfg.onClick}>
      {cfg.label}
    </button>
  );
}

function JobRow(props: JobActionProps) {
  const { j } = props;
  const barColor = ACTIVE.has(j.status) ? "var(--amber)" : "var(--pos, #00c853)";
  return (
    <div className="u-bt-1px-solid-border u-p-6px-0">
      <div className="u-d-flex u-gap-8px u-ai-center u-fw-wrap">
        <span className="mono cyan fs-micro">{j.job_id}</span>
        <span className="mono">{j.kind}</span>
        {statusBadge(j.status)}
        <span className="mono muted fs-micro">{j.created_at}</span>
        <span className="u-flex-1" />
        <JobActions {...props} />
      </div>
      <div className="u-d-flex u-gap-8px u-ai-center u-mt-4px">
        <div className="u-flex-1 u-bg-border u-h-6px">
          <div style={{ width: `${j.progress}%`, height: 6, background: barColor }} />
        </div>
        <span className="mono muted fs-micro">{j.progress}%</span>
      </div>
      {j.error && <div className="mono neg fs-micro">{j.error}</div>}
      {j.logs.length > 0 && <div className="mono muted fs-micro">{j.logs[j.logs.length - 1]}</div>}
    </div>
  );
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

  const empty = jobsQ.data?.items.length === 0;
  return (
    <div className="panel-body" style={{ maxHeight, overflowY: "auto" }}>
      {jobsQ.isPending && <div className="mono muted">LOADING…</div>}
      {jobsQ.isError && <ErrorCard err={jobsQ.error} onRetry={() => void jobsQ.refetch()} />}
      {empty && <div className="mono muted">NO JOBS.</div>}
      {jobsQ.data?.items.map((j: JobV1) => (
        <JobRow
          key={j.job_id}
          j={j}
          onCancel={cancelM.mutate}
          onResume={resumeM.mutate}
          onRetry={retryM.mutate}
          cancelPending={cancelM.isPending}
          resumePending={resumeM.isPending}
          retryPending={retryM.isPending}
        />
      ))}
    </div>
  );
}
