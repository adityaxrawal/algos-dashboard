import { describe, expect, it } from "vitest";
import { keepIfSame } from "../terminalStore";

describe("keepIfSame", () => {
  it("keeps the old reference when a poll returns equal data", () => {
    const prev = { jobs: [{ id: 1 }] };
    expect(keepIfSame(prev, { jobs: [{ id: 1 }] })).toBe(prev);
  });
  it("takes the new value when data changed", () => {
    const next = { jobs: [{ id: 2 }] };
    expect(keepIfSame({ jobs: [{ id: 1 }] }, next)).toBe(next);
  });
});
