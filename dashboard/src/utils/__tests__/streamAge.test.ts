import { describe, expect, it } from "vitest";
import { streamAgeLevel } from "../streamAge";

describe("streamAgeLevel", () => {
  it("ok within one missed heartbeat, amber past 20 s, bad past the 45 s dead threshold", () => {
    expect(streamAgeLevel(3, true)).toBe("ok");
    expect(streamAgeLevel(20, true)).toBe("ok");
    expect(streamAgeLevel(21, true)).toBe("warn");
    expect(streamAgeLevel(45, true)).toBe("warn");
    expect(streamAgeLevel(46, true)).toBe("bad");
  });
  it("off when disconnected or never received a frame", () => {
    expect(streamAgeLevel(3, false)).toBe("off");
    expect(streamAgeLevel(null, true)).toBe("off");
  });
});
