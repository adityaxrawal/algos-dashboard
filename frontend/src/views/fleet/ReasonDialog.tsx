import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type DeploymentV1 } from "../../api/v1";
import { depKeys } from "../../hooks/depKeys";
import { useTerminalStore } from "../../store/terminalStore";
import { fmtSizeFactor, reasonError, SIZE_FACTORS } from "../../utils/intervention";
import { ModalShell } from "./ModalShell";

export type Intervention = "pause" | "resume" | "size";

/** The reason field every manual intervention carries (M23.3): stored in the deployment journal and the audit log. */
export function ReasonField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const err = reasonError(value);
  return (
    <label className="u-d-flex u-fd-column u-gap-3px mono fs-chrome">
      REASON (journal + audit)
      <textarea className="input" rows={2} aria-label="Reason" value={value} onChange={(e) => onChange(e.target.value)}
        placeholder="why — e.g. RBI policy at 10:00, edge back inside the band" />
      {err && <span className="muted fs-micro">{err}</span>}
    </label>
  );
}

const TITLES: Record<Intervention, string> = { pause: "PAUSE", resume: "RESUME", size: "SIZE" };

/** Pause, resume or size change with a written reason; the size choice scales new entries only. */
export function ReasonDialog({ dep, kind, onClose }: { dep: DeploymentV1; kind: Intervention; onClose: () => void }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const [factor, setFactor] = useState<number>(dep.size_factor ?? 1);
  const m = useMutation({
    mutationFn: () => {
      const why = reason.trim();
      if (kind === "size") return v1.setSizeFactor(dep.deployment_id, factor, why);
      return v1.deploymentAction(dep.deployment_id, kind === "pause" ? "pause" : "start", { reason: why });
    },
    onSuccess: () => {
      showToast(`${dep.deployment_id}: ${TITLES[kind].toLowerCase()} OK`, "ok");
      void qc.invalidateQueries({ queryKey: depKeys.list });
      onClose();
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const blocked = reasonError(reason) !== null || (kind === "size" && factor === (dep.size_factor ?? 1));
  return (
    <ModalShell title={`${TITLES[kind]} ${dep.deployment_id}`} ariaLabel={`${TITLES[kind]} deployment`} onClose={onClose}>
      {kind === "size" && (
        <label className="u-d-flex u-gap-8px u-ai-center mono fs-chrome">
          SIZE FACTOR (new entries; exits never cut)
          <select className="input" aria-label="Size factor" value={factor} onChange={(e) => setFactor(Number(e.target.value))}>
            {SIZE_FACTORS.map((f) => <option key={f} value={f}>{fmtSizeFactor(f)}</option>)}
          </select>
          <span className="muted">now {fmtSizeFactor(dep.size_factor)}</span>
        </label>
      )}
      <ReasonField value={reason} onChange={setReason} />
      <div className="u-d-flex u-jc-flex-end u-gap-8px">
        <button className="btn" onClick={onClose}>CANCEL</button>
        <button className="btn btn-amber" disabled={blocked || m.isPending} onClick={() => m.mutate()}>CONFIRM {TITLES[kind]}</button>
      </div>
    </ModalShell>
  );
}
