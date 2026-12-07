import { describe, expect, it } from "vitest";
import { buildPipeline } from "../pipeline";

const promo = (o: Record<string, unknown> = {}) => ({ sessions: 0, required_sessions: 20, review: null, passed: false, ...o }) as never;
const run = (status: string) => ({ status }) as never;
const byId = (steps: ReturnType<typeof buildPipeline>["steps"], id: string) => steps.find((s) => s.id === id)!;

describe("buildPipeline (strategy → backtest → research → paper → review → live)", () => {
  it("a fresh strategy: nothing done, backtest is the next step", () => {
    const p = buildPipeline({ backtests: [], research: [], promotion: promo() });
    expect(p.steps.map((s) => s.id)).toEqual(["backtest", "research", "paper", "review", "live"]);
    expect(byId(p.steps, "backtest").state).toBe("active");
    expect(p.next?.id).toBe("backtest");
    expect(byId(p.steps, "live").state).toBe("blocked");
  });
  it("only completed backtests count (queued/failed/cancelled do not)", () => {
    expect(byId(buildPipeline({ backtests: [run("failed"), run("queued"), run("cancelled")], research: [], promotion: promo() }).steps, "backtest").state).toBe("active");
    const p = buildPipeline({ backtests: [run("failed"), run("completed"), run("completed")], research: [], promotion: promo() });
    expect(byId(p.steps, "backtest").state).toBe("done");
    expect(byId(p.steps, "backtest").detail).toBe("2 completed runs");
  });
  it("research is recommended but never gates: live can pass without it", () => {
    const p = buildPipeline({
      backtests: [run("completed")], research: [],
      promotion: promo({ sessions: 20, passed: true, review: { decision: "approve", reviewer: "a", notes: "n", created_at: "t", sessions_counted: 20 } }),
    });
    expect(byId(p.steps, "research").state).toBe("todo");
    expect(byId(p.steps, "research").optional).toBe(true);
    expect(byId(p.steps, "live").state).toBe("done");
    expect(p.next).toBeNull();
  });
  it("paper progress n/20: active while below, done at the requirement", () => {
    const mid = buildPipeline({ backtests: [run("completed")], research: [], promotion: promo({ sessions: 7 }) });
    expect(byId(mid.steps, "paper").state).toBe("active");
    expect(byId(mid.steps, "paper").detail).toBe("7/20 qualifying sessions");
    expect(mid.next?.id).toBe("paper");
    const full = buildPipeline({ backtests: [run("completed")], research: [], promotion: promo({ sessions: 20 }) });
    expect(byId(full.steps, "paper").state).toBe("done");
  });
  it("review: waits for the sessions, becomes the next step, a rejection blocks", () => {
    const early = buildPipeline({ backtests: [run("completed")], research: [], promotion: promo({ sessions: 5 }) });
    expect(byId(early.steps, "review").state).toBe("todo");
    const ready = buildPipeline({ backtests: [run("completed")], research: [], promotion: promo({ sessions: 20 }) });
    expect(byId(ready.steps, "review").state).toBe("active");
    expect(ready.next?.id).toBe("review");
    const rejected = buildPipeline({
      backtests: [run("completed")], research: [],
      promotion: promo({ sessions: 20, review: { decision: "reject", reviewer: "a", notes: "no", created_at: "t", sessions_counted: 20 } }),
    });
    expect(byId(rejected.steps, "review").state).toBe("blocked");
    expect(byId(rejected.steps, "live").state).toBe("blocked");
  });
  it("live is allowed exactly when the server says the gate passed (UI never recomputes the gate)", () => {
    const p = buildPipeline({ backtests: [], research: [], promotion: promo({ sessions: 20, passed: true }) });
    expect(byId(p.steps, "live").state).toBe("done");
  });
  it("unknown promotion data (still loading) leaves paper/review/live undetermined, not falsely done or blocked", () => {
    const p = buildPipeline({ backtests: [run("completed")], research: [], promotion: undefined });
    for (const id of ["paper", "review", "live"]) expect(byId(p.steps, id).state).toBe("unknown");
    expect(p.next).toBeNull();
  });
});
