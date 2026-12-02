import { describe, expect, it } from "vitest";
import { DENSITY_KEY, loadDensity, nextDensity, parseDensity, saveDensity } from "../density";

describe("density", () => {
  it("parses only the two known values; anything else is comfortable", () => {
    expect(parseDensity("compact")).toBe("compact");
    expect(parseDensity("comfortable")).toBe("comfortable");
    for (const bad of [null, undefined, "", "COMPACT", "dense", 3, {}]) expect(parseDensity(bad)).toBe("comfortable");
  });
  it("toggles", () => {
    expect(nextDensity("comfortable")).toBe("compact");
    expect(nextDensity("compact")).toBe("comfortable");
  });
  it("persists through a storage object and survives a storage that throws (private mode / blocked)", () => {
    const mem = new Map<string, string>();
    const ok = { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v) };
    saveDensity("compact", ok);
    expect(mem.get(DENSITY_KEY)).toBe("compact");
    expect(loadDensity(ok)).toBe("compact");
    const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
    expect(() => saveDensity("compact", broken)).not.toThrow();
    expect(loadDensity(broken)).toBe("comfortable");
  });
});
