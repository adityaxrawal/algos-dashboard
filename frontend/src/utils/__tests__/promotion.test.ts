import { describe, expect, it } from "vitest";
import type { PromotionStatus } from "../../api/v1";
import { approveBlocker, fmtBps } from "../promotion";

const base: PromotionStatus = {
  strategy_id: "s", sessions: 20, required_sessions: 20, min_session_minutes: 120, review: null, passed: false,
};
const checks = { applies: true, deployments: [], blocked: [], bad_flags: [], needs_explanation: false, explanation_min: 20 };

describe("approveBlocker (M31.4)", () => {
  it("needs the sessions first", () => {
    expect(approveBlocker({ ...base, sessions: 3 }, "")).toBe("3/20 qualifying paper sessions");
  });
  it("needs the paper checks of a gated strategy, not of one without a prereg", () => {
    expect(approveBlocker({ ...base, paper_checks: { ...checks, blocked: ["d1: no finished baseline"] } }, "")).toMatch(/baseline/);
    expect(approveBlocker({ ...base, paper_checks: { ...checks, applies: false, blocked: ["x"] } }, "")).toBeNull();
    expect(approveBlocker(base, "")).toBeNull();
  });
  it("a bad drift flag needs a written explanation", () => {
    const bad = { ...checks, needs_explanation: true, bad_flags: [{ deployment_id: "d1", id: "expectancy", level: "bad" as const, text: "loss" }] };
    expect(approveBlocker({ ...base, paper_checks: bad }, "too short")).toMatch(/explain/);
    expect(approveBlocker({ ...base, paper_checks: bad }, "two gap opens the model cannot see")).toBeNull();
  });
  it("formats bps", () => {
    expect(fmtBps(4.04)).toBe("4.0 bps");
    expect(fmtBps(null)).toBe("—");
  });
});
