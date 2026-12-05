import { describe, expect, it } from "vitest";
import { resolveParams } from "../cloneParams";

describe("resolveParams (BUG-7: clone must survive a late schema)", () => {
  const defaults = { fast: 10, slow: 30 };
  it("pending cloned params win over the schema defaults and a preset", () => {
    expect(resolveParams(defaults, { fast: 99 }, { fast: 5, slow: 7 })).toEqual({ fast: 5, slow: 7 });
  });
  it("without a clone: defaults, then preset values on top", () => {
    expect(resolveParams(defaults, { fast: 99 }, null)).toEqual({ fast: 99, slow: 30 });
    expect(resolveParams(defaults, undefined, null)).toEqual(defaults);
  });
  it("keys a cloned run does not have fall back to the defaults, so the form is complete", () => {
    expect(resolveParams(defaults, undefined, { fast: 5 })).toEqual({ fast: 5, slow: 30 });
  });
});
