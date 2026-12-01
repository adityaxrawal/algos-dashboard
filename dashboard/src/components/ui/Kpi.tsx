import type { ReactNode } from "react";
import { toneOf, type Tone } from "./tone";

interface KpiProps {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  /** Explicit tone, or pass `signOf` to derive pos/neg from a decimal string. */
  tone?: Tone | "amber" | "cyan";
  signOf?: string | null;
  /** Coloured left edge (the KPI tile pattern). */
  edge?: boolean;
  title?: string;
}

export function Kpi({ label, value, sub, tone, signOf, edge = false, title }: KpiProps) {
  const t = tone ?? (signOf !== undefined ? toneOf(signOf) : "muted");
  const cls = t === "pos" || t === "neg" || t === "amber" || t === "cyan" ? t : "";
  return (
    <div className={`kpi-box${edge && cls ? ` kpi-edge-${cls}` : ""}`} title={title}>
      <div className="kpi-label">{label}</div>
      <div className={`kpi-val ${cls}`}>{value}</div>
      {sub !== undefined && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

export function KpiStrip({ children }: { children: ReactNode }) {
  return <div className="kpi-strip">{children}</div>;
}
