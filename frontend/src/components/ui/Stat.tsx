import { fmtDec, type FmtDecOpts } from "../../utils/decimalFormat";
import { toneOf } from "./tone";

interface StatProps extends FmtDecOpts {
  value: string | null | undefined;
  /** Colour by sign (P&L). Off for plain quantities such as capital. */
  signed?: boolean;
  className?: string;
}

const SIGNED_TONE_CLASS: Record<string, string> = { pos: "pos", neg: "neg" };

function statToneClass(value: string | null | undefined, signed: boolean): string {
  return signed ? (SIGNED_TONE_CLASS[toneOf(value)] ?? "") : "";
}

/** A decimal-string number: tabular, Indian grouping, never float. Green/red only when `signed`. */
export function Stat({ value, signed = false, className = "", ...fmt }: StatProps) {
  const cls = statToneClass(value, signed);
  return <span className={`stat mono ${cls} ${className}`.trim()}>{fmtDec(value, { sign: signed, ...fmt })}</span>;
}
