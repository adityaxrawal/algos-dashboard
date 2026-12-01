import { describe, expect, it } from "vitest";
import { parseSeriesNames, seriesError } from "../series";

describe("series name helpers", () => {
  it("splits, lower-cases and de-duplicates", () => {
    expect(parseSeriesNames(" FII_net, dii_net  fii_net\nvix ")).toEqual(["fii_net", "dii_net", "vix"]);
    expect(parseSeriesNames("")).toEqual([]);
  });
  it("validates like the server", () => {
    expect(seriesError([])).toBeNull();
    expect(seriesError(["fii_net", "a1"])).toBeNull();
    expect(seriesError(["Bad Name"])).toMatch(/series/i);
    expect(seriesError(["ok", "has-dash"])).toMatch(/has-dash/);
    expect(seriesError(Array.from({ length: 21 }, (_, i) => `s${i}`))).toMatch(/20/);
  });
});
