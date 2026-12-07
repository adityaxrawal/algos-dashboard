import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type DeploymentStructure, type DeploymentV1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { Loading } from "../../components/ui/States";
import { depKeys } from "../../hooks/depKeys";
import { useTerminalStore } from "../../store/terminalStore";
import { decSign, toScaled } from "../../utils/decimal";
import { fmtDec } from "../../utils/decimalFormat";
import { payoffCurve } from "../../utils/structures";

type PayoffPt = { x: number; y: number };

function buildPayoffGeometry(pts: PayoffPt[], spot: number | null, w: number, h: number) {
  const minX = Math.min(...pts.map((p) => p.x));
  const maxX = Math.max(...pts.map((p) => p.x));
  const minY = Math.min(...pts.map((p) => p.y), 0);
  const maxY = Math.max(...pts.map((p) => p.y), 0);
  const sx = (x: number) => ((x - minX) / Math.max(maxX - minX, 1)) * w;
  const sy = (y: number) => h - 6 - ((y - minY) / Math.max(maxY - minY, 1)) * (h - 12);
  const poly = pts.map((p) => `${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(" ");
  const inRange = spot !== null && spot >= minX && spot <= maxX;
  return { zeroY: sy(0), spotX: inRange ? sx(spot) : null, poly };
}

function PayoffChart({ s }: { s: DeploymentStructure }) {
  const spot = s.spot ? Number(s.spot) : null;
  const pts = payoffCurve(s.legs, spot);
  if (pts.length === 0) return null;
  const W = 340;
  const H = 90;
  const { zeroY, spotX, poly } = buildPayoffGeometry(pts, spot, W, H);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: 360 }} role="img" aria-label={`Payoff at expiry for ${s.group_id}`}>
      <line x1={0} x2={W} y1={zeroY} y2={zeroY} stroke="var(--border, #333)" strokeDasharray="3 3" />
      {spotX !== null && <line x1={spotX} x2={spotX} y1={0} y2={H} stroke="var(--amber, #f5a524)" strokeDasharray="2 2" />}
      <polyline fill="none" stroke="var(--cyan, #4fd1c5)" strokeWidth="1.6" points={poly} />
    </svg>
  );
}

type StructureLeg = DeploymentStructure["legs"][number];

function legRowClasses(l: StructureLeg) {
  const sideCls = l.side === "BUY" ? "pos" : "neg";
  const sign = decSign(l.unrealized);
  const mtmCls = sign === -1 ? "neg" : "pos";
  return { sideCls, mtmCls, ltpText: l.ltp ?? "—" };
}

function LegRow({ l }: { l: StructureLeg }) {
  const { sideCls, mtmCls, ltpText } = legRowClasses(l);
  return (
    <tr>
      <td className="mono">{l.symbol}</td>
      <td className={`mono ${sideCls}`}>{l.side}</td>
      <td className="mono r">{l.qty}</td>
      <td className="mono r">{l.avg_price}</td>
      <td className="mono r">{ltpText}</td>
      <td className="mono r" title={l.iv_source === "assumed" ? "no usable LTP: assumed vol" : "implied from LTP"}>
        {l.iv_pct == null ? "—" : `${l.iv_pct.toFixed(1)}%${l.iv_source === "assumed" ? "*" : ""}`}
      </td>
      <td className={`mono r ${mtmCls}`}>{fmtDec(l.unrealized, { sign: true })}</td>
    </tr>
  );
}

function StructureLegsTable({ s }: { s: DeploymentStructure }) {
  return (
    <div className="u-mt-6px stack">
      <PayoffChart s={s} />
      <table className="term-table">
        <thead><tr><th>SYMBOL</th><th>SIDE</th><th>QTY</th><th>ENTRY</th><th>LTP</th><th>IV</th><th>MTM</th></tr></thead>
        <tbody>
          {s.legs.map((l) => <LegRow key={l.symbol} l={l} />)}
        </tbody>
      </table>
    </div>
  );
}

const SIGN_CLASS: Record<number, string> = { 1: "pos", [-1]: "neg" };

/** Max loss vs the deployment's own `max_loss_per_structure_inr` (no cap configured → the amount alone). */
function MaxLossReadout({ s }: { s: DeploymentStructure }) {
  const over = s.over_cap === true;
  if (!s.max_loss) {
    return <>MAX LOSS <b className={s.max_loss_cap ? "neg" : ""}>UNBOUNDED</b></>;
  }
  const ml = toScaled(s.max_loss);
  const cap = toScaled(s.max_loss_cap);
  const pct = ml !== null && cap !== null && cap > 0n ? Number((ml * 100n) / cap) : null;
  return (
    <>
      MAX LOSS <b className={over ? "neg" : ""}>{fmtDec(s.max_loss, { inr: true })}</b>
      {pct !== null && ` (${pct}% of ${fmtDec(s.max_loss_cap, { inr: true, dp: 0 })} cap)`}
    </>
  );
}

const GREEKS_BASIS: Record<string, string> = {
  implied: "IV from LTP",
  assumed: "σ 15% assumed (no usable LTP)",
  mixed: "IV from LTP; * legs assume σ 15%",
};

function StructureGreeks({ greeks, spot, basis }: { greeks: DeploymentStructure["greeks"]; spot: string | null; basis?: string | null }) {
  const spotSuffix = (spot ? ` · SPOT ${fmtDec(spot, { dp: 2 })}` : "") + (basis ? ` · ${GREEKS_BASIS[basis] ?? basis}` : "");
  return (
    <div className="mono muted fs-micro u-mt-4px">
      Δ {greeks.delta.toFixed(2)} · Γ {greeks.gamma.toFixed(4)} · Θ {greeks.theta.toFixed(2)}/d · ν {greeks.vega.toFixed(2)}
      {spotSuffix}
    </div>
  );
}

function structureSummary(s: DeploymentStructure) {
  const underlying = s.underlying ?? "F&O";
  const dte = s.dte ?? "—";
  const beText = s.breakevens.length ? s.breakevens.join(" / ") : "—";
  return `${underlying} · ${s.legs.length} legs · DTE ${dte} · BE ${beText}`;
}

function structureMtmClass(unrealized: string | null) {
  const sign = decSign(unrealized);
  return sign !== null ? (SIGN_CLASS[sign] ?? "") : "";
}

function StructureCard({
  s,
  open,
  flattenable,
  onToggle,
  onFlatten,
}: {
  s: DeploymentStructure;
  open: boolean;
  flattenable: boolean;
  onToggle: () => void;
  onFlatten: () => void;
}) {
  const glyph = open ? "▾" : "▸";
  return (
    <div className="panel" style={{ padding: 8 }}>
      <div className="u-d-flex u-ai-center u-jc-space-between u-gap-8px">
        <button type="button" className="btn btn-xs" onClick={onToggle}>{glyph} {s.group_id}</button>
        <span className="mono fs-chrome">{structureSummary(s)}</span>
        <span className="mono fs-chrome">
          CREDIT {fmtDec(s.net_credit, { inr: true })} · <MaxLossReadout s={s} />
        </span>
        <span className={`mono fs-chrome ${structureMtmClass(s.unrealized)}`}>MTM {fmtDec(s.unrealized, { sign: true, inr: true })}</span>
        {flattenable && <button type="button" className="btn btn-xs btn-neg" onClick={onFlatten}>FLATTEN GROUP</button>}
      </div>
      <StructureGreeks greeks={s.greeks} spot={s.spot} basis={s.greeks_basis} />
      {open && <StructureLegsTable s={s} />}
    </div>
  );
}

function useFlattenStructure(id: string, onDone: () => void) {
  const showToast = useTerminalStore((st) => st.showToast);
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (groupId: string) => v1.flattenStructure(id, groupId),
    onSuccess: () => {
      showToast("Structure flattened (all legs closed)", "ok");
      onDone();
      void qc.invalidateQueries({ queryKey: depKeys.positions(id) });
      void qc.invalidateQueries({ queryKey: ["v1", "dep", id, "structures"] });
    },
    onError: (e) => {
      showToast(formatError(e), "err");
      void qc.invalidateQueries({ queryKey: ["v1", "dep", id, "structures"] }); // some legs may have closed
    },
  });
}

function StructuresList({
  items,
  expanded,
  flattenable,
  onToggle,
  onFlatten,
}: {
  items: DeploymentStructure[];
  expanded: Record<string, boolean>;
  flattenable: boolean;
  onToggle: (groupId: string) => void;
  onFlatten: (groupId: string) => void;
}) {
  if (items.length === 0) return <div className="mono muted">NO F&amp;O LEG GROUPS.</div>;
  return (
    <>
      {items.map((s) => (
        <StructureCard
          key={s.group_id}
          s={s}
          open={Boolean(expanded[s.group_id])}
          flattenable={flattenable}
          onToggle={() => onToggle(s.group_id)}
          onFlatten={() => onFlatten(s.group_id)}
        />
      ))}
    </>
  );
}

function FlattenStructureConfirm({
  target,
  busy,
  onConfirm,
  onCancel,
}: {
  target: string | null;
  busy: boolean;
  onConfirm: (groupId: string) => void;
  onCancel: () => void;
}) {
  if (!target) return null;
  return (
    <TypedConfirm
      title={`FLATTEN STRUCTURE ${target}`}
      phrase={target}
      actionLabel="FLATTEN ALL LEGS"
      busy={busy}
      onConfirm={() => onConfirm(target)}
      onCancel={onCancel}
    >
      <div className="mono fs-chrome">
        Closes every leg in group {target} through the risk gate. Short legs are bought back first; if one cannot be
        closed, the long hedges are kept on.
      </div>
    </TypedConfirm>
  );
}

/** F&O leg-group structures: spread/condor summary, payoff at expiry, Greeks, max-loss gauge, and atomic group flatten. */
export function StructuresPanel({ dep, flattenable }: { dep: DeploymentV1; flattenable: boolean }) {
  const id = dep.deployment_id;
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [flattenTarget, setFlattenTarget] = useState<string | null>(null);

  const q = useQuery({
    queryKey: ["v1", "dep", id, "structures"],
    queryFn: () => v1.deploymentStructures(id),
    refetchInterval: flattenable ? 15_000 : false,
  });
  const flat = useFlattenStructure(id, () => setFlattenTarget(null));

  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;

  return (
    <div className="stack" data-testid="structures-panel">
      <FlattenStructureConfirm
        target={flattenTarget}
        busy={flat.isPending}
        onConfirm={(gid) => flat.mutate(gid)}
        onCancel={() => setFlattenTarget(null)}
      />
      <StructuresList
        items={q.data.items}
        expanded={expanded}
        flattenable={flattenable}
        onToggle={(gid) => setExpanded((m) => ({ ...m, [gid]: !m[gid] }))}
        onFlatten={setFlattenTarget}
      />
    </div>
  );
}
