/** Equity curve with drawdown underlay (inline SVG, no chart lib). */
export function EquityChart({ points }: { points: { ts: string; equity: number }[] }) {
  if (points.length < 2) return <div className="mono muted">NOT ENOUGH EQUITY POINTS.</div>;
  const W = 800;
  const H = 220;
  const eq = points.map((p) => p.equity);
  let peak = eq[0];
  const dd = eq.map((v) => {
    peak = Math.max(peak, v);
    return peak > 0 ? (v - peak) / peak : 0;
  });
  const minE = Math.min(...eq);
  const maxE = Math.max(...eq);
  const span = maxE - minE || 1;
  const x = (i: number) => (i / (eq.length - 1)) * W;
  const y = (v: number) => H - 6 - ((v - minE) / span) * (H - 12);
  const line = eq.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const minDd = Math.min(...dd) || -1e-9;
  const ddPath =
    `M0,0 ` + dd.map((v, i) => `L${x(i).toFixed(1)},${((v / minDd) * 40).toFixed(1)}`).join(" ") + ` L${W},0 Z`;
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Equity curve">
        <polyline fill="none" stroke="var(--cyan, #4fd1c5)" strokeWidth="1.5" points={line} />
      </svg>
      <svg viewBox={`0 0 ${W} 40`} width="100%" role="img" aria-label="Drawdown" style={{ display: "block" }}>
        <path d={ddPath} fill="var(--neg, #e5484d)" opacity="0.45" />
      </svg>
      <div className="mono muted" style={{ fontSize: "var(--fs-micro)", display: "flex", justifyContent: "space-between" }}>
        <span>{points[0].ts.slice(0, 10)}</span>
        <span>
          equity {eq[0].toFixed(0)} → {eq[eq.length - 1].toFixed(0)} · max DD {(Math.min(...dd) * 100).toFixed(2)}%
        </span>
        <span>{points[points.length - 1].ts.slice(0, 10)}</span>
      </div>
    </div>
  );
}
