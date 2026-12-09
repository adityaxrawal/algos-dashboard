/** M23.3 (QS-MON-05): every manual pause / stop / resume / size change carries a written reason (journal + audit). */

export const REASON_MIN = 5;

/** Why the reason cannot be sent yet, or null when it is fine. Mirrors the server's ≥ 5 characters after trimming. */
export function reasonError(text: string): string | null {
  const n = text.trim().length;
  if (n === 0) return "a reason is required";
  if (n < REASON_MIN) return `at least ${REASON_MIN} characters`;
  return null;
}

/** Size factors offered by F1's SIZE control (new entries only; exits are never cut). */
export const SIZE_FACTORS = [1, 0.75, 0.5, 0.25] as const;

export function fmtSizeFactor(f: number | undefined | null): string {
  return `×${Number(f ?? 1).toString()}`;
}
