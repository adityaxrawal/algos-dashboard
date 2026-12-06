import type { BacktestRunRow, PromotionStatus, ResearchRow } from "../api/v1";

export type StepState = "done" | "active" | "todo" | "blocked" | "unknown";
export type StepId = "backtest" | "research" | "paper" | "review" | "live";

export interface PromotionStep {
  id: StepId;
  label: string;
  state: StepState;
  detail: string;
  /** Recommended, never gates going live (the server's gate is paper sessions + an approved review). */
  optional?: boolean;
  /** Where the work for this step happens. */
  workspace: "F4_BACKTEST" | "F12_RESEARCH" | "F1_FLEET" | "F2_STRATEGY";
}

export interface Pipeline {
  steps: PromotionStep[];
  /** First unfinished required step, or null when everything is done / not yet determinable. */
  next: PromotionStep | null;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

type PromotionSummary = Pick<PromotionStatus, "sessions" | "required_sessions" | "review" | "passed">;

function buildReviewStep(p: PromotionSummary, paperDone: boolean): PromotionStep {
  const decision = p.review?.decision;
  const state: StepState =
    decision === "approve" ? "done" : decision === "reject" ? "blocked" : paperDone ? "active" : "todo";
  const detail = decision
    ? `${decision === "approve" ? "approved" : "rejected"} by ${p.review?.reviewer}`
    : paperDone
      ? "ready for a review"
      : "after the paper sessions";
  return { id: "review", label: "REVIEW", state, detail, workspace: "F2_STRATEGY" };
}

function buildPromotionSteps(p: PromotionSummary | undefined): [PromotionStep, PromotionStep, PromotionStep] {
  if (!p) {
    const unknown = { state: "unknown" as const, detail: "loading…" };
    return [
      { id: "paper", label: "PAPER", workspace: "F1_FLEET", ...unknown },
      { id: "review", label: "REVIEW", workspace: "F2_STRATEGY", ...unknown },
      { id: "live", label: "LIVE", workspace: "F1_FLEET", ...unknown },
    ];
  }
  const paperDone = p.sessions >= p.required_sessions;
  const paper: PromotionStep = {
    id: "paper",
    label: "PAPER",
    state: paperDone ? "done" : "active",
    detail: `${p.sessions}/${p.required_sessions} qualifying sessions`,
    workspace: "F1_FLEET",
  };
  const review = buildReviewStep(p, paperDone);
  const live: PromotionStep = {
    id: "live",
    label: "LIVE",
    state: p.passed ? "done" : "blocked",
    detail: p.passed ? "gate passed" : "blocked until the gate passes",
    workspace: "F1_FLEET",
  };
  return [paper, review, live];
}

/**
 * Build → validate → paper → review → live for ONE strategy. Pure presentation of server facts: the live gate itself is
 * `promotion.passed` from the API and is never recomputed here.
 */
export function buildPipeline(input: {
  backtests: Pick<BacktestRunRow, "status">[];
  research: Pick<ResearchRow, "kind">[];
  promotion: PromotionSummary | undefined;
}): Pipeline {
  const completed = input.backtests.filter((b) => b.status === "completed").length;
  const backtest: PromotionStep = {
    id: "backtest",
    label: "BACKTEST",
    state: completed > 0 ? "done" : "active",
    detail: completed > 0 ? plural(completed, "completed run", "completed runs") : "no completed run yet",
    workspace: "F4_BACKTEST",
  };
  const research: PromotionStep = {
    id: "research",
    label: "RESEARCH",
    optional: true,
    state: input.research.length > 0 ? "done" : "todo",
    detail: input.research.length > 0 ? plural(input.research.length, "run", "runs") : "optimise / walk-forward (recommended)",
    workspace: "F12_RESEARCH",
  };
  const steps = [backtest, research, ...buildPromotionSteps(input.promotion)];
  const next = input.promotion === undefined
    ? null
    : steps.find((s) => !s.optional && s.id !== "live" && (s.state === "active" || s.state === "todo")) ?? null;
  return { steps, next };
}
