import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1, type DeploymentStructure, type DeploymentV1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { Loading } from "../../components/ui/States";
import { depKeys } from "../../hooks/useDeploymentStream";
import { useTerminalStore } from "../../store/terminalStore";
import { decSign, fmtDec } from "../../utils/decimal";
import { payoffCurve } from "../../utils/structures";

const PER_POS_MAX_LOSS_CAP = 7500;

function PayoffChart({ s }: { s: DeploymentStructure }) {
  const spot = s.spot ? Number(s.spot) : null;
  const pts = payoffCurve(s.legs, spot);
  if (pts.length === 0) return null;
  const W = 340;
  const H = 90;
  const xs = pts.map((p) => p.x);
  const ys = pts.map((p) => p.y);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const minY = Math.min(...ys, 0);
  const maxY = Math.max(...ys, 0);
  const dx = Math.max(maxX - minX, 1);
  const dy = Math.max(maxY - minY, 1);
  const sx = (x: number) => ((x - minX) / dx) * W;
  const sy = (y: number) => H - 6 - ((y - minY) / dy) * (H - 12);
  const poly = pts.map((p) => `${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(" ");
  const zeroY = sy(0);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: 360 }} role="img" aria-label={`Payoff at expiry for ${s.group_id}`}>
      <line x1={0} x2={W} y1={zeroY} y2={zeroY} stroke="var(--border, #333)" strokeDasharray="3 3" />
      {spot !== null && spot >= minX && spot <= maxX && (
        <line x1={sx(spot)} x2={sx(spot)} y1={0} y2={H} stroke="var(--amber, #f5a524)" strokeDasharray="2 2" />
      )}
      <polyline fill="none" stroke="var(--cyan, #4fd1c5)" strokeWidth="1.6" points={poly} />
    </svg>
  );
}

/** F&O leg-group structures: spread/condor summary, payoff at expiry, Greeks, max-loss gauge, and atomic group flatten. */
export function StructuresPanel({ dep, flattenable }: { dep: DeploymentV1; flattenable: boolean }) {
  const id = dep.deployment_id;
  const showToast = useTerminalStore((st) => st.showToast);
  const qc = useQueryClient();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [flattenTarget, setFlattenTarget] = useState<string | null>(null);

  const q = useQuery({
    queryKey: ["v1", "dep", id, "structures"],
    queryFn: () => v1.deploymentStructures(id),
    refetchInterval: flattenable ? 15_000 : false,
  });

  const flat = useMutation({
    mutationFn: (groupId: string) => v1.flattenStructure(id, groupId),
    onSuccess: () => {
      showToast("Structure flatten queued (all legs)", "ok");
      setFlattenTarget(null);
      void qc.invalidateQueries({ queryKey: depKeys.positions(id) });
      void qc.invalidateQueries({ queryKey: ["v1", "dep", id, "structures"] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });

  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const items = q.data.items;
  if (items.length === 0) return <div className="mono muted">NO F&amp;O LEG GROUPS.</div>;

  return (
    <div className="stack" data-testid="structures-panel">
      {flattenTarget && (
        <TypedConfirm
          title={`FLATTEN STRUCTURE ${flattenTarget}`}
          phrase={flattenTarget}
          actionLabel="FLATTEN ALL LEGS"
          busy={flat.isPending}
          onConfirm={() => flat.mutate(flattenTarget)}
          onCancel={() => setFlattenTarget(null)}
        >
          <div className="mono fs-chrome">Closes every leg in group {flattenTarget} atomically through the risk gate.</div>
        </TypedConfirm>
      )}
      {items.map((s) => {
        const open = Boolean(expanded[s.group_id]);
        const mlNum = s.max_loss ? Number(s.max_loss) : null;
        const mlPct = mlNum !== null ? Math.min(100, Math.round((mlNum / PER_POS_MAX_LOSS_CAP) * 100)) : null;
        const unSign = decSign(s.unrealized) ?? 0;
        return (
          <div key={s.group_id} className="panel" style={{ padding: 8 }}>
            <div className="u-d-flex u-ai-center u-jc-space-between u-gap-8px">
              <button
                type="button"
                className="btn btn-xs"
                onClick={() => setExpanded((m) => ({ ...m, [s.group_id]: !open }))}
              >
                {open ? "▾" : "▸"} {s.group_id}
              </button>
              <span className="mono fs-chrome">
                {s.underlying ?? "F&O"} · {s.legs.length} legs · DTE {s.dte ?? "—"} · BE {s.breakevens.length ? s.breakevens.join(" / ") : "—"}
              </span>
              <span className="mono fs-chrome">
                CREDIT {fmtDec(s.net_credit, { inr: true })} · MAX LOSS{" "}
                <b className={mlNum !== null && mlNum > PER_POS_MAX_LOSS_CAP ? "neg" : ""}>
                  {s.max_loss ? fmtDec(s.max_loss, { inr: true }) : "UNBOUNDED"}
                </b>
                {mlPct !== null && ` (${mlPct}% of ₹7,500 cap)`}
              </span>
              <span className={`mono fs-chrome ${unSign > 0 ? "pos" : unSign < 0 ? "neg" : ""}`}>
                MTM {fmtDec(s.unrealized, { sign: true, inr: true })}
              </span>
              {flattenable && (
                <button type="button" className="btn btn-xs btn-neg" onClick={() => setFlattenTarget(s.group_id)}>
                  FLATTEN GROUP
                </button>
              )}
            </div>
            <div className="mono muted fs-micro u-mt-4px">
              Δ {s.greeks.delta.toFixed(2)} · Γ {s.greeks.gamma.toFixed(4)} · Θ {s.greeks.theta.toFixed(2)}/d · ν {s.greeks.vega.toFixed(2)}
              {s.spot && ` · SPOT ${fmtDec(s.spot, { dp: 2 })}`}
            </div>
            {open && (
              <div className="u-mt-6px stack">
                <PayoffChart s={s} />
                <table className="term-table">
                  <thead><tr><th>SYMBOL</th><th>SIDE</th><th>QTY</th><th>ENTRY</th><th>LTP</th><th>MTM</th></tr></thead>
                  <tbody>
                    {s.legs.map((l) => (
                      <tr key={l.symbol}>
                        <td className="mono">{l.symbol}</td>
                        <td className={`mono ${l.side === "BUY" ? "pos" : "neg"}`}>{l.side}</td>
                        <td className="mono r">{l.qty}</td>
                        <td className="mono r">{l.avg_price}</td>
                        <td className="mono r">{l.ltp ?? "—"}</td>
                        <td className={`mono r ${(decSign(l.unrealized) ?? 0) >= 0 ? "pos" : "neg"}`}>{fmtDec(l.unrealized, { sign: true })}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
