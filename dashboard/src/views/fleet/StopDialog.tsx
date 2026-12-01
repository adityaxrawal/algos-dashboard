import { useMutation, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1, type DeploymentV1 } from "../../api/v1";
import { depKeys } from "../../hooks/useDeploymentStream";
import { useTerminalStore } from "../../store/terminalStore";

/** Stop with an explicit choice: square off open positions, or hold them (DASHBOARD_SPEC §7 confirmations). */
export function StopDialog({ dep, onClose }: { dep: DeploymentV1; onClose: () => void }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const stopM = useMutation({
    mutationFn: (squareOff: boolean) => v1.deploymentAction(dep.deployment_id, "stop", { square_off: squareOff }),
    onSuccess: (_r, squareOff) => {
      showToast(`${dep.deployment_id} stopped (${squareOff ? "positions squared off" : "positions held"})`, "ok");
      void qc.invalidateQueries({ queryKey: depKeys.list });
      onClose();
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-box" role="dialog" aria-label="Stop deployment" style={{ maxWidth: 480 }} onClick={(e) => e.stopPropagation()}>
        <div className="panel-head"><span>STOP {dep.deployment_id}{dep.mode === "live" ? " (LIVE)" : ""}</span></div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>
            What should happen to open positions? {dep.mode === "live" ? "Held live positions stay open at the broker unmanaged." : "Held paper positions are restored if the deployment is started again."}
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <button className="btn" onClick={onClose}>CANCEL</button>
            <button className="btn" disabled={stopM.isPending} onClick={() => stopM.mutate(false)}>STOP &amp; HOLD POSITIONS</button>
            <button className="btn btn-neg" disabled={stopM.isPending} onClick={() => stopM.mutate(true)}>STOP &amp; SQUARE OFF</button>
          </div>
        </div>
      </div>
    </div>
  );
}
