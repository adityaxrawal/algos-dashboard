import { describe, expect, it } from "vitest";
import { sparkPoints, zeroLineY } from "../spark";

describe("sparkline helpers", () => {
  it("maps min to the bottom and max to the top, left to right", () => {
    const pts = sparkPoints([1, 3, 2], 100, 50, 0).split(" ").map((p) => p.split(",").map(Number));
    expect(pts[0]).toEqual([0, 50]);
    expect(pts[1]).toEqual([50, 0]);
    expect(pts[2][0]).toBe(100);
    expect(pts[2][1]).toBeCloseTo(25);
  });

  it("is safe for flat, single-point and empty input", () => {
    expect(sparkPoints([], 100, 50)).toBe("");
    expect(sparkPoints([5], 100, 50)).toBe("");
    const flat = sparkPoints([2, 2, 2], 100, 50, 0).split(" ").map((p) => Number(p.split(",")[1]));
    expect(new Set(flat).size).toBe(1);
    expect(flat.every(Number.isFinite)).toBe(true);
  });

  it("places the zero line inside the plot only when the series crosses zero", () => {
    expect(zeroLineY([-1, 1], 50, 0)).toBeCloseTo(25);
    expect(zeroLineY([1, 2, 3], 50, 0)).toBeNull();
    expect(zeroLineY([-3, -2], 50, 0)).toBeNull();
  });
});
