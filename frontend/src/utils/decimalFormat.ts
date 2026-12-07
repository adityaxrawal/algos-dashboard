import { DECIMAL_ONE, DECIMAL_SCALE, toScaled } from "./decimal";

/** Indian digit grouping (12,34,567) applied to an integer digit string. */
function groupIndian(int: string): string {
  if (int.length <= 3) return int;
  const last3 = int.slice(-3);
  const rest = int.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return `${rest},${last3}`;
}

export interface FmtDecOpts {
  dp?: number;
  /** Prefix "+" for positives (zero stays unsigned). */
  sign?: boolean;
  /** Prefix ₹ after the sign. */
  inr?: boolean;
}

/** Format a decimal string without ever converting through float. Rounds half away from zero. */
export function fmtDec(v: string | number | null | undefined, opts: FmtDecOpts = {}): string {
  const { dp = 2, sign = false, inr = false } = opts;
  const s = toScaled(v);
  if (s === null) return "—";
  const neg = s < 0n;
  let abs = neg ? -s : s;
  const drop = DECIMAL_SCALE - Math.min(dp, DECIMAL_SCALE);
  if (drop > 0) {
    const unit = 10n ** BigInt(drop);
    abs = ((abs + unit / 2n) / unit) * unit;
  }
  const int = (abs / DECIMAL_ONE).toString();
  const fracFull = (abs % DECIMAL_ONE).toString().padStart(DECIMAL_SCALE, "0");
  const frac = dp > 0 ? fracFull.slice(0, Math.min(dp, DECIMAL_SCALE)).padEnd(dp, "0") : "";
  const isZero = abs === 0n;
  const prefix = isZero ? "" : neg ? "-" : sign ? "+" : "";
  return `${prefix}${inr ? "₹" : ""}${groupIndian(int)}${frac ? `.${frac}` : ""}`;
}
