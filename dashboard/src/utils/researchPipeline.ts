import type { GateStatus, PreregCard, ResearchPipelineStep } from "../api/v1";

export type Tone = "pos" | "amber" | "neg" | "muted" | "cyan";

export const OUTCOME_WORD: Record<PreregCard["outcome"], string> = {
  draft: "DRAFT", open: "OPEN", passed: "PASSED", accepted: "ACCEPTED", failed: "FAILED", spent: "HOLD-OUT USED",
};
export const outcomeTone = (o: PreregCard["outcome"]): Tone => (o === "accepted" || o === "passed" || o === "spent" ? "pos" : o === "failed" ? "neg" : o === "open" ? "amber" : "muted");

export const STEP_GLYPH: Record<ResearchPipelineStep["state"], { ch: string; tone: Tone }> = {
  done: { ch: "●", tone: "pos" }, fail: { ch: "✕", tone: "neg" }, pending: { ch: "○", tone: "amber" }, skipped: { ch: "–", tone: "muted" },
};

export const GATE_WORD: Record<GateStatus, string> = { open: "LOCKED", passed: "UNLOCKED (§6.2 passed)", failed: "CLOSED FOR GOOD (§6.2 failed)", spent: "USED (final run recorded)" };
export const gateTone = (g: GateStatus): Tone => (g === "failed" ? "neg" : g === "open" ? "amber" : "pos");

export const checkResultTone = (r: "pass" | "fail" | "untestable"): Tone => (r === "pass" ? "pos" : r === "fail" ? "neg" : "muted");

/** How many §6.2 checks passed, failed and could not be tested — the one-line verdict above the table. */
export function checkTally(checks: { result: "pass" | "fail" | "untestable" }[]): { pass: number; fail: number; untestable: number } {
  return { pass: checks.filter((c) => c.result === "pass").length, fail: checks.filter((c) => c.result === "fail").length, untestable: checks.filter((c) => c.result === "untestable").length };
}

export const decisionTone = (d: string): Tone => (d === "pass" ? "pos" : d === "fail" ? "neg" : "muted");
