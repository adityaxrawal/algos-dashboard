import type { ReactNode } from "react";
import { headroom } from "../../utils/headroom";

interface GaugeProps {
  label: string;
  used: string | null | undefined;
  limit: string | null | undefined;
  /** Rendered next to the label, e.g. "₹12,000 / ₹50,000". */
  readout?: ReactNode;
}

/** Used-vs-limit bar: amber from 80 %, red at the limit. No limit set → an explicit "no limit" (not an empty bar). */
export function Gauge({ label, used, limit, readout }: GaugeProps) {
  const { pct, level } = headroom(used, limit);
  return (
    <div className="gauge" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
      <div className="gauge-row">
        <span className="gauge-label">{label}</span>
        <span className="gauge-read mono">{level === "none" ? "no limit" : readout}</span>
      </div>
      <div className="gauge-track">
        <div className={`gauge-fill gauge-${level}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}
