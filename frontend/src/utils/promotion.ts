import type { PromotionStatus } from "../api/v1";

/** M31.4: why APPROVE is not allowed yet (null = it is): sessions, the paper checks, then the drift explanation. */
export function approveBlocker(p: PromotionStatus, explanation: string): string | null {
  if (p.sessions < p.required_sessions) return `${p.sessions}/${p.required_sessions} qualifying paper sessions`;
  const c = p.paper_checks;
  if (!c || !c.applies) return null;
  if (c.blocked.length) return c.blocked[0];
  const min = c.explanation_min ?? 20;
  if (c.needs_explanation && explanation.trim().length < min) {
    return `${c.bad_flags.length} 'bad' drift flag(s): explain why they are acceptable (≥ ${min} characters)`;
  }
  return null;
}

export function fmtBps(v: number | null | undefined): string {
  return v == null ? "—" : `${v.toFixed(1)} bps`;
}
