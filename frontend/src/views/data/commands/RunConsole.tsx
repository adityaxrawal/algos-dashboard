import { useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../../api/errors";
import { v1 } from "../../../api/v1";
import { ErrorCard } from "../../../components/terminal/QueryStates";
import { Badge } from "../../../components/ui";
import { useNow } from "../../../hooks/useNow";
import { useTerminalStore } from "../../../store/terminalStore";
import { elapsedText, runTone } from "../../../utils/commandRun";
import { fmtNum } from "../../../utils/format";
import { fmtIstDateTime } from "../../../utils/istTime";

export const runKey = (id: string) => ["v1", "data-command-run", id] as const;

/** Right: the run's live log tail (polled each second while it runs), elapsed time, exit code and its meaning, CANCEL. */
export function RunConsole({ runId }: { runId: string | null }) {
  const qc = useQueryClient();
  const showToast = useTerminalStore((s) => s.showToast);
  const now = useNow(1000);
  const q = useQuery({
    queryKey: runKey(runId ?? ""),
    queryFn: () => v1.dataCommandRun(runId!),
    enabled: !!runId,
    refetchInterval: (query) => (query.state.data && ["queued", "running"].includes(query.state.data.status) ? 1000 : false),
  });
  const cancel = useMutation({
    mutationFn: () => v1.cancelDataCommandRun(runId!),
    onSuccess: () => { showToast("Cancel sent (SIGTERM; SIGKILL after 20 s)", "ok"); void qc.invalidateQueries({ queryKey: runKey(runId!) }); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const pre = useRef<HTMLPreElement>(null);
  const text = q.data?.log?.text ?? "";
  useEffect(() => {
    if (pre.current) pre.current.scrollTop = pre.current.scrollHeight;
  }, [text]);
  useEffect(() => {
    if (q.data && !["queued", "running"].includes(q.data.status)) void qc.invalidateQueries({ queryKey: ["v1", "data-commands"] });
  }, [q.data?.status, q.data, qc]);

  if (!runId) return <div className="mono muted fs-micro" data-testid="run-console">Run a command to see its output here.</div>;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const r = q.data;
  if (!r) return <div className="mono muted">Loading run…</div>;
  const running = r.status === "queued" || r.status === "running";
  return (
    <div className="stack-sm" data-testid="run-console" data-status={r.status}>
      <div className="row u-gap-6px u-fw-wrap">
        <span className="mono amber">{r.recipe ? `make ${r.command}` : r.command}</span>
        <Badge tone={runTone(r.status)}>{r.status.toUpperCase()}</Badge>
        <span className="mono muted fs-micro">started {fmtIstDateTime(r.created_at)} IST · {elapsedText(r.created_at, r.finished_at, now)}</span>
        {r.recipe && running && <span className="mono muted fs-micro">{r.progress}%</span>}
        {running && (
          <button className="btn btn-xs btn-neg" disabled={cancel.isPending || r.cancel_requested} onClick={() => cancel.mutate()}
            data-testid="cancel-run">{r.cancel_requested ? "CANCELLING…" : "CANCEL"}</button>
        )}
      </div>
      {r.preview.map((p, i) => <div key={i} className="mono fs-micro muted">$ {p}</div>)}
      {!running && (
        <div className="mono fs-micro" data-testid="run-exit">
          exit {r.exit_code ?? "—"}: <span className={r.status === "completed" ? "pos" : "neg"}>{r.meaning ?? r.error}</span>
        </div>
      )}
      {r.summary && (
        <div className="mono fs-micro muted">
          requests {fmtNum(r.summary.requests, 0)} · written {fmtNum(r.summary.written, 0)} · skipped {fmtNum(r.summary.skipped, 0)} ·
          failed {fmtNum(r.summary.failed, 0)} · holes {fmtNum(r.summary.holes, 0)}
        </div>
      )}
      {r.log?.truncated && <div className="mono muted fs-micro">showing the last 64 KiB of {r.log_file}</div>}
      <pre ref={pre} className="mono fs-micro u-maxh-420px u-ov-auto" data-testid="run-log">{text || "(no output yet)"}</pre>
    </div>
  );
}
