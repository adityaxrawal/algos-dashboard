import type { EdgeState } from "../api/v1";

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

/** M23.1 edge-decay badge: label, colour class and hover text, or null when there is nothing to show. */
export function edgeBadge(e: EdgeState | null | undefined): { text: string; cls: string; title: string } | null {
  if (!e) return null;
  const pct = (x?: number) => (x === undefined ? "?" : `${(x * 100).toFixed(2)}%`);
  const band = `cum ${pct(e.cum_return)} vs band ${pct(e.p5)}…${pct(e.p95)} after ${e.sessions} sessions`;
  switch (e.status) {
    case "no_band": return { text: "NO BAND", cls: "badge-muted", title: e.why ?? "no gate OOS returns for this config" };
    case "warming": return { text: `EDGE ${e.sessions}/10`, cls: "badge-muted", title: e.why ?? "judged from session 10" };
    case "below": return { text: "EDGE BELOW", cls: "badge-neg", title: band };
    case "above": return { text: "EDGE ABOVE", cls: "badge-pos", title: band };
    default: return { text: "EDGE IN BAND", cls: "badge-muted", title: band };
  }
}
