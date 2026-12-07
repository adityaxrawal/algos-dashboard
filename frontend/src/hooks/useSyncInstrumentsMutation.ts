import { useMutation, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/errors";
import { v1 } from "../api/v1";
import { useTerminalStore } from "../store/terminalStore";

/** Queues an instrument master refresh, invalidates jobs, and toasts the result. */
export function useSyncInstrumentsMutation(label: string, onSynced?: () => void) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => v1.syncInstruments({ refresh: true }),
    onSuccess: (r) => {
      showToast(`${label} (${r.job_id})`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "jobs"] });
      onSynced?.();
    },
    onError: (err) => showToast(formatError(err), "err"),
  });
}
