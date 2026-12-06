import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type DeploymentV1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { depKeys } from "../../hooks/depKeys";
import { useTerminalStore } from "../../store/terminalStore";
import { ModalShell } from "./ModalShell";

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

function PreflightCheckItem({ c }: { c: { id: string; passed: boolean; detail: string } }) {
  const [tone, label] = c.passed ? ["pos", "PASS"] : ["neg", "FAIL"];
  const remediation = c.passed ? undefined : REMEDIATION[c.id];
  return (
    <div className="mono fs-chrome">
      <span className={tone}>{label}</span> {c.id} — <span className="muted">{c.detail}</span>
      {remediation && <div className="amber u-ml-36px">→ {remediation}</div>}
    </div>
  );
}

function LivePreflightModal({
  strategyId,
  pf,
  checks,
  onClose,
}: {
  strategyId: string;
  pf: { isPending: boolean; isError: boolean; error: unknown; refetch: () => Promise<unknown> };
  checks: { id: string; passed: boolean; detail: string }[];
  onClose: () => void;
}) {
  return (
    <ModalShell
      title={`LIVE PRE-FLIGHT — ${strategyId}`}
      ariaLabel="Live pre-flight"
      onClose={onClose}
      boxClassName="u-mw-560px u-bc-neg"
      headClassName="u-c-neg"
      bodyClassName="u-d-flex u-fd-column u-gap-6px"
    >
      {pf.isPending && <div className="mono muted">CHECKING BROKER…</div>}
      {pf.isError && <ErrorCard err={pf.error} onRetry={() => void pf.refetch()} />}
      {checks.map((c) => <PreflightCheckItem key={c.id} c={c} />)}
      <div className="u-d-flex u-jc-flex-end u-gap-8px">
        <button className="btn" onClick={() => void pf.refetch()}>RE-CHECK</button>
        <button className="btn" onClick={onClose}>CLOSE</button>
      </div>
    </ModalShell>
  );
}

function useTokenCountdown() {
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  useEffect(() => {
    if (secondsLeft === null) return;
    const tick = (s: number | null) => (s && s > 0 ? s - 1 : s);
    const id = window.setInterval(() => setSecondsLeft(tick), 1000);
    return () => window.clearInterval(id);
  }, [secondsLeft]);
  return [secondsLeft, setSecondsLeft] as const;
}

function LiveConfirmBody({
  dep,
  checkCount,
  maxLoss,
  secondsLeft,
}: {
  dep: DeploymentV1;
  checkCount: number;
  maxLoss: string | null | undefined;
  secondsLeft: number | null;
}) {
  return (
    <div className="mono u-fs-chrome u-lh-1-7">
      <span className="pos">All {checkCount} pre-flight checks passed.</span><br />
      REAL-MONEY orders will be sent to Dhan.<br />
      Capital ₹{dep.capital} · {dep.instrument_ids.length} instrument(s) · params {JSON.stringify(dep.params)}<br />
      Max daily loss (global): <b>{maxLoss ? `₹${maxLoss}` : "NOT SET"}</b> · live minimum-size caps apply (1 lot / ₹50,000 unless raised on F5).<br />
      {secondsLeft !== null && <span className="amber">token expires in {secondsLeft}s</span>}
    </div>
  );
}

function useLiveStartAction(
  deploymentId: string,
  phrase: string,
  setSecondsLeft: (s: number) => void,
  refetchPreflight: () => Promise<unknown>,
  onClose: () => void,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const c = await v1.liveConfirmation(deploymentId, phrase);
      setSecondsLeft(c.expires_in_s);
      return v1.deploymentAction(deploymentId, "start", { confirm_token: c.confirm_token });
    },
    onSuccess: () => {
      showToast(`LIVE: ${deploymentId} started`, "err");
      void qc.invalidateQueries({ queryKey: depKeys.list });
      onClose();
    },
    onError: (e) => {
      showToast(formatError(e), "err");
      void refetchPreflight();
    },
  });
}

function useLivePreflight(deploymentId: string) {
  const pf = useQuery({ queryKey: ["v1", "dep", deploymentId, "live-preflight"], queryFn: () => v1.deploymentPreflight(deploymentId) });
  const ready = Boolean(pf.data?.ready);
  const checks = pf.data ? pf.data.checks : [];
  return { pf, ready, checks };
}

/**
 * Live start, steps 1–3 (DASHBOARD_SPEC §8): pre-flight must be all-green → type "<strategy> LIVE"
 * (one-time 60 s token) → start with the token. Shows exactly what will run and the max loss.
 */
export function LiveStartDialog({ dep, onClose }: { dep: DeploymentV1; onClose: () => void }) {
  const [secondsLeft, setSecondsLeft] = useTokenCountdown();
  const { pf, ready, checks } = useLivePreflight(dep.deployment_id);
  const limits = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits });
  const phrase = `${dep.strategy_id} LIVE`;
  const goM = useLiveStartAction(dep.deployment_id, phrase, setSecondsLeft, () => pf.refetch(), onClose);

  if (!ready) {
    return <LivePreflightModal strategyId={dep.strategy_id} pf={pf} checks={checks} onClose={onClose} />;
  }

  const maxLoss = limits.data ? limits.data.limits.max_daily_loss : undefined;
  return (
    <TypedConfirm title={`GO LIVE — ${dep.strategy_id}`} phrase={phrase} actionLabel="START LIVE TRADING" busy={goM.isPending} onConfirm={() => goM.mutate()} onCancel={onClose}>
      <LiveConfirmBody dep={dep} checkCount={checks.length} maxLoss={maxLoss} secondsLeft={secondsLeft} />
    </TypedConfirm>
  );
}
