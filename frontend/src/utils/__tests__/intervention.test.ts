import { describe, expect, it } from "vitest";
import { fmtSizeFactor, reasonError } from "../intervention";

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
