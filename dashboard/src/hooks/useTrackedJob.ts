import { useEffect, useRef, useState } from "react";
import { formatError } from "../api/client";
import { useTerminalStore } from "../store/terminalStore";
import type { JobRecord } from "../types/terminal";

interface UseTrackedJobOptions {
  onCompleted?: (job: JobRecord) => void | Promise<void>;
}

export function useTrackedJob(options?: UseTrackedJobOptions) {
  const jobs = useTerminalStore((s) => s.jobs);
  const refreshCore = useTerminalStore((s) => s.refreshCore);
  const showToast = useTerminalStore((s) => s.showToast);

  const [trackedJobId, setTrackedJobId] = useState<string | null>(null);
  const [handledJobId, setHandledJobId] = useState<string | null>(null);
  const onCompletedRef = useRef(options?.onCompleted);
  onCompletedRef.current = options?.onCompleted;

  const activeJob = jobs.find((j) => j.status === "running" || j.status === "queued");
  const trackedJob = trackedJobId ? jobs.find((j) => j.job_id === trackedJobId) : undefined;

  useEffect(() => {
    if (!activeJob && !(trackedJob && (trackedJob.status === "queued" || trackedJob.status === "running"))) {
      return;
    }
    const id = window.setInterval(() => refreshCore(), 1500);
    return () => window.clearInterval(id);
  }, [activeJob?.job_id, trackedJob?.status, refreshCore]);

  useEffect(() => {
    if (!trackedJob || trackedJob.job_id === handledJobId) return;
    if (trackedJob.status === "completed") {
      setHandledJobId(trackedJob.job_id);
      void onCompletedRef.current?.(trackedJob);
    } else if (trackedJob.status === "failed") {
      setHandledJobId(trackedJob.job_id);
      const codePrefix = trackedJob.error_code ? `[${trackedJob.error_code}] ` : "";
      showToast(`${codePrefix}${trackedJob.error || `Job ${trackedJob.job_id} failed`}`, "err");
    }
  }, [trackedJob, handledJobId, showToast]);

  const submitJob = async (
    starter: () => Promise<JobRecord>,
    queuedMsg: string,
    extra?: () => void,
  ) => {
    try {
      const job = await starter();
      setTrackedJobId(job.job_id);
      setHandledJobId(null);
      await refreshCore();
      showToast(queuedMsg.replace("{id}", job.job_id), "info");
      extra?.();
    } catch (err) {
      showToast(formatError(err), "err");
    }
  };

  return { activeJob, trackedJob, submitJob };
}
