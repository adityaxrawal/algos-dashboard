import { describe, expect, it } from "vitest";
import { headroom } from "../../../utils/headroom";
import { isTypingTarget, nextTabIndex, subTabIndexForKey } from "../subTabKeys";
import { toneOf } from "../tone";

describe("subTabIndexForKey", () => {
  it("maps 1..n to 0-based indices and ignores the rest", () => {
    expect(subTabIndexForKey("1", 3)).toBe(0);
    expect(subTabIndexForKey("3", 3)).toBe(2);
    expect(subTabIndexForKey("4", 3)).toBeNull();
    expect(subTabIndexForKey("0", 3)).toBeNull();
    expect(subTabIndexForKey("a", 3)).toBeNull();
    expect(subTabIndexForKey("12", 12)).toBeNull(); // single keys only
  });
});

describe("nextTabIndex (arrow keys wrap)", () => {
  it("wraps both ways and supports Home/End", () => {
    expect(nextTabIndex(0, "ArrowRight", 3)).toBe(1);
    expect(nextTabIndex(2, "ArrowRight", 3)).toBe(0);
    expect(nextTabIndex(0, "ArrowLeft", 3)).toBe(2);
    expect(nextTabIndex(1, "Home", 3)).toBe(0);
    expect(nextTabIndex(1, "End", 3)).toBe(2);
    expect(nextTabIndex(1, "x", 3)).toBeNull();
  });
});

describe("isTypingTarget", () => {
  it("does not hijack digits typed into form controls", () => {
    expect(isTypingTarget({ tagName: "INPUT" })).toBe(true);
    expect(isTypingTarget({ tagName: "textarea" })).toBe(true);
    expect(isTypingTarget({ tagName: "SELECT" })).toBe(true);
    expect(isTypingTarget({ tagName: "DIV", isContentEditable: true })).toBe(true);
    expect(isTypingTarget({ tagName: "BUTTON" })).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });
});

describe("headroom", () => {
  it("is ok below 80%, warn from 80%, crit at or over 100%", () => {
    expect(headroom("0", "100").level).toBe("ok");
    expect(headroom("79.99", "100").level).toBe("ok");
    expect(headroom("80", "100").level).toBe("warn");
    expect(headroom("100", "100").level).toBe("crit");
    expect(headroom("150", "100").pct).toBe(100); // bar never overflows
  });
  it("treats a missing or zero limit as unlimited, not as 0/0", () => {
    expect(headroom("5", null).level).toBe("none");
    expect(headroom("5", "0").level).toBe("none");
    expect(headroom(null, "100").level).toBe("none");
  });
  it("uses absolute used value (a loss of -90 against a 100 limit is 90%)", () => {
    expect(headroom("-90", "100").pct).toBe(90);
  });
});

describe("toneOf", () => {
  it("pos/neg/zero by decimal sign, muted for missing", () => {
    expect(toneOf("1.5")).toBe("pos");
    expect(toneOf("-0.01")).toBe("neg");
    expect(toneOf("0.00")).toBe("zero");
    expect(toneOf(null)).toBe("muted");
  });
});
