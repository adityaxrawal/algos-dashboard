import { describe, expect, it } from "vitest";
import type { JsonSchemaProp } from "../../../api/v1";
import { defaultRanges, gridSize, rangesError, toRangesPayload } from "../researchForm";
import { verdict } from "../researchVerdict";

const props: Record<string, JsonSchemaProp> = {
  fast: { type: "integer", default: 10, minimum: 2, maximum: 200 },
  mult: { type: "number", default: 1.5, minimum: 0.1, maximum: 5 },
  qty: { type: "integer", default: 100, minimum: 1 },
  mode: { type: "string", enum: ["a", "b"], default: "a" },
  flag: { type: "boolean", default: false },
  label: { type: "string", default: "x" },
};

describe("research parameter ranges", () => {
  it("builds searchable rows only for numeric, enum and boolean params; none included by default", () => {
    const rows = defaultRanges(props);
    expect(Object.keys(rows).sort()).toEqual(["fast", "flag", "mode", "mult", "qty"]);
    expect(Object.values(rows).every((r) => r.include === false)).toBe(true);
  });

  it("seeds numeric ranges around the default and inside schema bounds", () => {
    const r = defaultRanges(props);
    expect(Number(r.fast.min)).toBeGreaterThanOrEqual(2);
    expect(Number(r.fast.max)).toBeGreaterThan(Number(r.fast.min));
    expect(Number(r.fast.step)).toBeGreaterThan(0);
    expect(Number(r.mult.min)).toBeGreaterThanOrEqual(0.1);
    expect(Number(r.mult.max)).toBeLessThanOrEqual(5);
    expect(r.mode.values).toEqual(["a", "b"]);
  });

  it("sends only included params, numeric ranges as numbers and enums as value lists", () => {
    const rows = defaultRanges(props);
    rows.fast = { ...rows.fast, include: true, min: "5", max: "15", step: "5" };
    rows.mode = { ...rows.mode, include: true };
    expect(toRangesPayload(rows, props)).toEqual({
      fast: { min: 5, max: 15, step: 5 },
      mode: { values: ["a", "b"] },
    });
  });

  it("counts the grid like the server (float-safe, inclusive)", () => {
    const rows = defaultRanges(props);
    rows.fast = { ...rows.fast, include: true, min: "5", max: "15", step: "5" }; // 3
    rows.mult = { ...rows.mult, include: true, min: "0.1", max: "0.5", step: "0.1" }; // 5
    rows.mode = { ...rows.mode, include: true }; // 2
    expect(gridSize(rows, props)).toBe(30);
  });

  it("validates like the server", () => {
    const rows = defaultRanges(props);
    expect(rangesError(rows, props)).toMatch(/at least one/i);
    rows.fast = { ...rows.fast, include: true, min: "10", max: "5", step: "1" };
    expect(rangesError(rows, props)).toMatch(/fast.*max/i);
    rows.fast = { ...rows.fast, min: "1", max: "5", step: "0" };
    expect(rangesError(rows, props)).toMatch(/fast.*step/i);
    rows.fast = { ...rows.fast, min: "1", max: "5", step: "1" };
    expect(rangesError(rows, props)).toBeNull();
    rows.fast = { ...rows.fast, min: "abc" };
    expect(rangesError(rows, props)).toMatch(/fast/i);
  });
});

describe("plain-language verdicts", () => {
  it("flags a likely-overfit winner", () => {
    expect(verdict({ deflated_sharpe: 0.3, pbo: 0.7, plateau_score: 0.2 }).level).toBe("bad");
  });
  it("passes a robust winner", () => {
    expect(verdict({ deflated_sharpe: 0.97, pbo: 0.1, plateau_score: 0.85 }).level).toBe("good");
  });
  it("is cautious when evidence is mixed or missing", () => {
    expect(verdict({ deflated_sharpe: 0.96, pbo: 0.6, plateau_score: null }).level).toBe("warn");
    expect(verdict(null).level).toBe("warn");
  });
});
