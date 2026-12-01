import { fmtDec, type FmtDecOpts } from "../../utils/decimal";
import { toneOf } from "./tone";

interface StatProps extends FmtDecOpts {
  value: string | null | undefined;
  /** Colour by sign (P&L). Off for plain quantities such as capital. */
  signed?: boolean;
  className?: string;
}

/** A decimal-string number: tabular, Indian grouping, never float. Green/red only when `signed`. */
export function Stat({ value, signed = false, className = "", ...fmt }: StatProps) {
  const tone = signed ? toneOf(value) : "muted";
  const cls = signed && (tone === "pos" || tone === "neg") ? tone : "";
  return <span className={`stat mono ${cls} ${className}`.trim()}>{fmtDec(value, { sign: signed, ...fmt })}</span>;
}
