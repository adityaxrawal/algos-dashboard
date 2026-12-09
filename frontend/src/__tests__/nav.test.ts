import { describe, expect, it } from "vitest";
import { keyToWorkspace, modeOf, screensOf, workspaceFromSearch, searchWithWorkspace } from "../nav";
import { MODES } from "../navConfig";
import { WORKSPACES } from "../workspaces";

describe("navigation model", () => {
  it("every workspace belongs to exactly one mode (nothing orphaned, nothing duplicated)", () => {
    const seen = MODES.flatMap((m) => m.screens);
    expect(new Set(seen).size).toBe(seen.length);
    expect([...seen].sort()).toEqual(WORKSPACES.map((w) => w.id).sort());
  });
  it("four modes, each with 1..9 screens (digit hotkeys)", () => {
    expect(MODES.map((m) => m.id)).toEqual(["MONITOR", "BUILD", "DATA", "SYSTEM"]);
    for (const m of MODES) {
      expect(m.screens.length).toBeGreaterThan(0);
      expect(m.screens.length).toBeLessThanOrEqual(9);
    }
  });
  it("modeOf / screensOf agree", () => {
    expect(modeOf("F4_BACKTEST").id).toBe("BUILD");
    expect(modeOf("F5_BLOTTER").id).toBe("MONITOR");
    expect(modeOf("MONITOR").id).toBe("MONITOR");
    expect(modeOf("F10_SYSTEM").id).toBe("SYSTEM");
    expect(screensOf("DATA")).toEqual(["F3_INSTRUMENTS", "F6_DATA"]);
  });
  it("Monitor mode opens on the cockpit; the screens keep the documented order", () => {
    expect(screensOf("MONITOR")[0]).toBe("MONITOR");
    expect(screensOf("BUILD")).toEqual(["F2_STRATEGY", "F4_BACKTEST", "F12_RESEARCH", "F13_LIBRARY"]);
    expect(screensOf("SYSTEM")).toEqual(["F7_LOGS", "F10_SYSTEM", "F8_SETTINGS"]);
  });
  it("F-keys and the backtick still reach exactly the screens they always did", () => {
    const expected: Record<string, string> = {
      "`": "MONITOR", F1: "F1_FLEET", F2: "F2_STRATEGY", F3: "F3_INSTRUMENTS", F4: "F4_BACKTEST", F5: "F5_BLOTTER", F6: "F6_DATA",
      F7: "F7_LOGS", F8: "F8_SETTINGS", F9: "F9_BROKER", F10: "F10_SYSTEM", F11: "F11_ACCOUNT", F12: "F12_RESEARCH",
      F13: "F13_LIBRARY",
    };
    for (const [k, ws] of Object.entries(expected)) expect(keyToWorkspace(k)).toBe(ws);
    expect(keyToWorkspace("F14")).toBeNull();
    expect(keyToWorkspace("a")).toBeNull();
  });
});

describe("workspace deep links (?ws=)", () => {
  it("opens the named workspace; unknown or missing values mean 'no deep link' (the app then lands on Monitor)", () => {
    expect(workspaceFromSearch("?ws=F5_BLOTTER")).toBe("F5_BLOTTER");
    expect(workspaceFromSearch("?lib=x&ws=F2_STRATEGY")).toBe("F2_STRATEGY");
    expect(workspaceFromSearch("?ws=NOPE")).toBeNull();
    expect(workspaceFromSearch("?lib=x")).toBeNull();
    expect(workspaceFromSearch("")).toBeNull();
  });
  it("writing keeps the other filters and drops ws for the default landing page", () => {
    expect(searchWithWorkspace("?lib=x", "F2_STRATEGY")).toBe("?lib=x&ws=F2_STRATEGY");
    expect(searchWithWorkspace("?ws=F2_STRATEGY&status=filled", "F5_BLOTTER")).toBe("?status=filled&ws=F5_BLOTTER");
    expect(searchWithWorkspace("?ws=F2_STRATEGY", "MONITOR")).toBe("");
  });
});

