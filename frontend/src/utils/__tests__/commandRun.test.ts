import { describe, expect, it } from "vitest";
import { ageText, durationText, elapsedText, runTone } from "../commandRun";

describe("run console text (M33.6)", () => {
  const now = Date.parse("2026-12-11T10:00:00Z");
  it("durations and elapsed time", () => {
    expect(durationText(42)).toBe("42 s");
    expect(durationText(185)).toBe("3 min 05 s");
    expect(durationText(7620)).toBe("2 h 07 min");
    expect(elapsedText("2026-12-11T09:59:00Z", null, now)).toBe("1 min 00 s");
    expect(elapsedText("2026-12-11T09:00:00Z", "2026-12-11T09:00:30Z", now)).toBe("30 s");
    expect(elapsedText(null, null, now)).toBe("—");
  });
  it("ages and tones", () => {
    expect(ageText("2026-12-11T09:55:00Z", now)).toBe("5 min ago");
    expect(ageText("2026-12-09T10:00:00Z", now)).toBe("2 d ago");
    expect(ageText(null, now)).toBe("never");
    expect(runTone("failed")).toBe("neg");
    expect(runTone("interrupted")).toBe("amber");
    expect(runTone(undefined)).toBe("muted");
  });
});
