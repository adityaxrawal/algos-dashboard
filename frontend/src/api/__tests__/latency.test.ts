import { beforeEach, describe, expect, it } from "vitest";
import { getLatency, recordLatency, resetLatency } from "../latency";

describe("latency tracker", () => {
  beforeEach(resetLatency);
  it("is unknown until the first sample", () => {
    expect(getLatency().lastMs).toBeNull();
  });
  it("keeps last and a smoothed median of the last samples (one slow request must not flap the footer)", () => {
    for (const ms of [20, 22, 21, 23, 900]) recordLatency(ms, 1000);
    const l = getLatency();
    expect(l.lastMs).toBe(900);
    expect(l.medianMs).toBe(22);
    expect(l.at).toBe(1000);
  });
  it("keeps at most the last 20 samples", () => {
    for (let i = 0; i < 100; i++) recordLatency(i, i);
    expect(getLatency().samples).toBe(20);
  });
});
