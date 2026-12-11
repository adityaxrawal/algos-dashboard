import { describe, expect, it } from "vitest";
import { DATA_TABS, dataTabHref, parseDataTab } from "../dataTabs";

describe("F6 tab state (M33.5)", () => {
  it("has the four tabs in order", () => {
    expect(DATA_TABS.map((t) => t.id)).toEqual(["health", "commands", "explore", "integrity"]);
  });
  it("reads a known tab and falls back to HEALTH", () => {
    expect(parseDataTab("commands")).toBe("commands");
    expect(parseDataTab("integrity")).toBe("integrity");
    expect(parseDataTab(null)).toBe("health");
    expect(parseDataTab("nope")).toBe("health");
  });
  it("keeps the tab in the URL, other params untouched, the default left out", () => {
    const href = dataTabHref("http://x/?mode=paper", "commands");
    expect(new URL(href).searchParams.get("f6")).toBe("commands");
    expect(new URL(href).searchParams.get("mode")).toBe("paper");
    expect(new URL(dataTabHref(href, "health")).searchParams.has("f6")).toBe(false);
  });
});
