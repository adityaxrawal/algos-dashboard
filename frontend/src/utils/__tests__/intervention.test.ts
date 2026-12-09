import { describe, expect, it } from "vitest";
import { edgeBadge, fmtSizeFactor, reasonError } from "../intervention";

describe("reasonError (M23.3)", () => {
  it("needs a written reason of at least five characters after trimming", () => {
    expect(reasonError("")).toBe("a reason is required");
    expect(reasonError("   ")).toBe("a reason is required");
    expect(reasonError("  ok  ")).toBe("at least 5 characters");
    expect(reasonError(" risk off ")).toBeNull();
  });
});

describe("fmtSizeFactor", () => {
  it("shows the factor, full size when unset", () => {
    expect(fmtSizeFactor(0.5)).toBe("×0.5");
    expect(fmtSizeFactor(undefined)).toBe("×1");
  });
});

describe("edgeBadge (M23.1)", () => {
  it("names the band position and shows the numbers on hover", () => {
    expect(edgeBadge(null)).toBeNull();
    expect(edgeBadge({ status: "warming", sessions: 4 })?.text).toBe("EDGE 4/10");
    const below = edgeBadge({ status: "below", sessions: 12, cum_return: -0.05, p5: -0.02, p95: 0.04 });
    expect(below).toMatchObject({ text: "EDGE BELOW", cls: "badge-neg" });
    expect(below?.title).toContain("-5.00%");
    expect(edgeBadge({ status: "no_band", sessions: 0 })?.text).toBe("NO BAND");
  });
});
