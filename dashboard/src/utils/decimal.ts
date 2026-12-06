/**
 * Decimal-string arithmetic for money (CLAUDE.md rule 7: money is never float).
 * Values are parsed into BigInt at a fixed 1e-6 scale, so sums are exact; the API already sends decimal strings.
 */

export const DECIMAL_SCALE = 6;
export const DECIMAL_ONE = 10n ** BigInt(DECIMAL_SCALE);
const NUM_RE = /^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/;

/** Parse a decimal string to a scaled BigInt (truncating beyond 6 dp). Null for missing/garbage. */
export function toScaled(v: string | number | null | undefined): bigint | null {
  if (v === null || v === undefined) return null;
  const m = NUM_RE.exec(String(v).trim());
  if (!m) return null;
  const [, sign, intPart = "", fracPart = "", exp = "0"] = m;
  if (intPart === "" && fracPart === "") return null;
  const e = Number(exp);
  if (!Number.isInteger(e) || Math.abs(e) > 40) return null;
  const digits = BigInt((intPart || "0") + fracPart); // value = digits * 10^(e - len(frac))
  const shift = e - fracPart.length + DECIMAL_SCALE;
  const scaled = shift >= 0 ? digits * 10n ** BigInt(shift) : digits / 10n ** BigInt(-shift);
  return sign === "-" ? -scaled : scaled;
}

function fromScaled(n: bigint): string {
  const neg = n < 0n;
  const abs = neg ? -n : n;
  const int = abs / DECIMAL_ONE;
  const frac = (abs % DECIMAL_ONE).toString().padStart(DECIMAL_SCALE, "0").replace(/0+$/, "");
  const body = frac ? `${int}.${frac}` : `${int}`;
  return neg && abs !== 0n ? `-${body}` : body;
}

/** Exact sum of decimal strings; null/undefined/unparseable entries are ignored. */
export function sumDec(values: Iterable<string | number | null | undefined>): string {
  let total = 0n;
  for (const v of values) {
    const s = toScaled(v);
    if (s !== null) total += s;
  }
  return fromScaled(total);
}

export function decSign(v: string | number | null | undefined): -1 | 0 | 1 | null {
  const s = toScaled(v);
  if (s === null) return null;
  return s === 0n ? 0 : s < 0n ? -1 : 1;
}

export function decCmp(a: string | number | null | undefined, b: string | number | null | undefined): -1 | 0 | 1 {
  const x = toScaled(a) ?? 0n;
  const y = toScaled(b) ?? 0n;
  return x === y ? 0 : x < y ? -1 : 1;
}

/** |v| as a decimal string (null/garbage → "0"). */
export function absDec(v: string | number | null | undefined): string {
  const s = toScaled(v) ?? 0n;
  return fromScaled(s < 0n ? -s : s);
}

/** v × n for an integer n (quantity × price), exact. */
export function mulInt(v: string | number | null | undefined, n: number): string {
  const s = toScaled(v) ?? 0n;
  return fromScaled(s * BigInt(Math.trunc(n)));
}
