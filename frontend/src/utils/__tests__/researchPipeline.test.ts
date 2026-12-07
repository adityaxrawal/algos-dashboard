import { describe, expect, it } from "vitest";
import { OUTCOME_WORD, checkResultTone, checkTally, decisionTone, gateTone, outcomeTone } from "../researchPipeline";

describe("pipeline helpers", () => {
  it("outcome tones: only failure is red, accepted/passed green, open amber", () => {
    expect([outcomeTone("accepted"), outcomeTone("failed"), outcomeTone("open"), outcomeTone("draft")]).toEqual(["pos", "neg", "amber", "muted"]);
    expect(OUTCOME_WORD.spent).toBe("HOLD-OUT USED");
  });
  it("gate tones", () => {
    expect([gateTone("failed"), gateTone("open"), gateTone("passed"), gateTone("spent")]).toEqual(["neg", "amber", "pos", "pos"]);
  });
  it("tally counts each result", () => {
    expect(checkTally([{ result: "pass" }, { result: "fail" }, { result: "fail" }, { result: "untestable" }])).toEqual({ pass: 1, fail: 2, untestable: 1 });
  });
  it("result and decision tones", () => {
    expect(checkResultTone("untestable")).toBe("muted");
    expect([decisionTone("pass"), decisionTone("fail"), decisionTone("trial")]).toEqual(["pos", "neg", "muted"]);
  });
});
