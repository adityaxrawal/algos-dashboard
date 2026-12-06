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

const KPI_TONE_CLASS: Record<string, string> = {
  pos: "pos",
  neg: "neg",
  amber: "amber",
  cyan: "cyan",
};

function kpiToneClass(tone: KpiProps["tone"], signOf: string | null | undefined): string {
  const t = tone ?? (signOf !== undefined ? toneOf(signOf) : "muted");
  return KPI_TONE_CLASS[t] ?? "";
}

export function Kpi({ label, value, sub, tone, signOf, edge = false, title }: KpiProps) {
  const cls = kpiToneClass(tone, signOf);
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
