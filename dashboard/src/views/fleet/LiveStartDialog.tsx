import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1, type DeploymentV1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { depKeys } from "../../hooks/useDeploymentStream";
import { useTerminalStore } from "../../store/terminalStore";

const REMEDIATION: Record<string, string> = {
  live_enabled: "Set LIVE_TRADING_ENABLED=true in .env and restart the API.",
  credentials: "Add Dhan credentials on F9 BROKER.",
  token: "Renew the access token on F9 BROKER (needs ≥ 2 h of validity).",
  static_ip: "Whitelist this machine's public IP in the Dhan developer console (F9 shows the mismatch).",
  dhan_kill_switch: "The Dhan account kill switch is ACTIVE — deactivate it in Dhan before going live.",
  funds: "Add funds or lower the deployment capital.",
  risk_limits: "Set global max daily loss and max open positions on F5.",
  market_open: "Live orders are only allowed 09:15–15:30 IST on trading days.",
  kill_switch: "Release the platform kill switch on F5.",
  reconciled: "Reconcile on F9: resolve or acknowledge broker/local differences.",
  promotion: "Complete the paper sessions and record an approved promotion review on F2.",
};

/**
 * Live start, steps 1–3 (DASHBOARD_SPEC §8): pre-flight must be all-green → type "<strategy> LIVE"
 * (one-time 60 s token) → start with the token. Shows exactly what will run and the max loss.
 */
export function LiveStartDialog({ dep, onClose }: { dep: DeploymentV1; onClose: () => void }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const pf = useQuery({ queryKey: ["v1", "dep", dep.deployment_id, "live-preflight"], queryFn: () => v1.deploymentPreflight(dep.deployment_id) });
  const limits = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits });
  const phrase = `${dep.strategy_id} LIVE`;

  const goM = useMutation({
    mutationFn: async () => {
      const c = await v1.liveConfirmation(dep.deployment_id, phrase);
      setSecondsLeft(c.expires_in_s);
      return v1.deploymentAction(dep.deployment_id, "start", { confirm_token: c.confirm_token });
    },
    onSuccess: () => {
      showToast(`LIVE: ${dep.deployment_id} started`, "err");
      void qc.invalidateQueries({ queryKey: depKeys.list });
      onClose();
    },
    onError: (e) => {
      showToast(formatError(e), "err");
      void pf.refetch();
    },
  });

  useEffect(() => {
    if (secondsLeft === null) return;
    const id = window.setInterval(() => setSecondsLeft((s) => (s === null || s <= 0 ? s : s - 1)), 1000);
    return () => window.clearInterval(id);
  }, [secondsLeft]);

  const checks = pf.data?.checks ?? [];
  const ready = Boolean(pf.data?.ready);
  const maxLoss = limits.data?.limits.max_daily_loss;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  if (!ready) {
    return (
      <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
        <div className="modal-box u-mw-560px u-bc-neg" role="dialog" aria-modal="true" aria-label="Live pre-flight">
          <div className="panel-head u-c-neg"><span>LIVE PRE-FLIGHT — {dep.strategy_id}</span></div>
          <div className="panel-body u-d-flex u-fd-column u-gap-6px">
            {pf.isPending && <div className="mono muted">CHECKING BROKER…</div>}
            {pf.isError && <ErrorCard err={pf.error} onRetry={() => void pf.refetch()} />}
            {checks.map((c) => (
              <div key={c.id} className="mono fs-chrome">
                <span className={c.passed ? "pos" : "neg"}>{c.passed ? "PASS" : "FAIL"}</span> {c.id} — <span className="muted">{c.detail}</span>
                {!c.passed && REMEDIATION[c.id] && <div className="amber u-ml-36px">→ {REMEDIATION[c.id]}</div>}
              </div>
            ))}
            <div className="u-d-flex u-jc-flex-end u-gap-8px">
              <button className="btn" onClick={() => void pf.refetch()}>RE-CHECK</button>
              <button className="btn" onClick={onClose}>CLOSE</button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <TypedConfirm title={`GO LIVE — ${dep.strategy_id}`} phrase={phrase} actionLabel="START LIVE TRADING" busy={goM.isPending} onConfirm={() => goM.mutate()} onCancel={onClose}>
      <div className="mono u-fs-chrome u-lh-1-7">
        <span className="pos">All {checks.length} pre-flight checks passed.</span><br />
        REAL-MONEY orders will be sent to Dhan.<br />
        Capital ₹{dep.capital} · {dep.instrument_ids.length} instrument(s) · params {JSON.stringify(dep.params)}<br />
        Max daily loss (global): <b>{maxLoss ? `₹${maxLoss}` : "NOT SET"}</b> · live minimum-size caps apply (1 lot / ₹50,000 unless raised on F5).<br />
        {secondsLeft !== null && <span className="amber">token expires in {secondsLeft}s</span>}
      </div>
    </TypedConfirm>
  );
}
