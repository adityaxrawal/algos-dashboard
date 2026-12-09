import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type DeploymentV1 } from "../../api/v1";
import { depKeys } from "../../hooks/depKeys";
import { useTerminalStore } from "../../store/terminalStore";
import { reasonError } from "../../utils/intervention";
import { ModalShell } from "./ModalShell";
import { ReasonField } from "./ReasonDialog";

/** Stop with an explicit choice: square off open positions, or hold them (DASHBOARD_SPEC §7 confirmations). */
export function StopDialog({ dep, onClose }: { dep: DeploymentV1; onClose: () => void }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const stopM = useMutation({
    mutationFn: (squareOff: boolean) => v1.deploymentAction(dep.deployment_id, "stop", { square_off: squareOff, reason: reason.trim() }),
    onSuccess: (_r, squareOff) => {
      showToast(`${dep.deployment_id} stopped (${squareOff ? "positions squared off" : "positions held"})`, "ok");
      void qc.invalidateQueries({ queryKey: depKeys.list });
      onClose();
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return (
    <ModalShell
      title={`STOP ${dep.deployment_id}${dep.mode === "live" ? " (LIVE)" : ""}`}
      ariaLabel="Stop deployment"
      onClose={onClose}
    >
      <div className="mono fs-chrome">
        What should happen to open positions? {dep.mode === "live" ? "Held live positions stay open at the broker unmanaged." : "Held paper positions are restored if the deployment is started again."}
      </div>
      <ReasonField value={reason} onChange={setReason} />
      <div className="u-d-flex u-jc-flex-end u-gap-8px">
        <button className="btn" onClick={onClose}>CANCEL</button>
        <button className="btn" disabled={stopM.isPending || reasonError(reason) !== null} onClick={() => stopM.mutate(false)}>STOP &amp; HOLD POSITIONS</button>
        <button className="btn btn-neg" disabled={stopM.isPending || reasonError(reason) !== null} onClick={() => stopM.mutate(true)}>STOP &amp; SQUARE OFF</button>
      </div>
    </ModalShell>
  );
}
