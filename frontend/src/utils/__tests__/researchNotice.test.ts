import { describe, expect, it } from "vitest";
import { describeTrialPreview, holdoutMax, universeBadge } from "../researchNotice";

const pv = (o: Record<string, unknown> = {}) =>
  ({ prereg: "pr-x", status: "open", holdout_start: "2025-12-01", reads_holdout: false, locked: false, reason: null, trials_recorded: 12, new_trials: 1, ...o }) as never;

describe("describeTrialPreview", () => {
  it("says nothing for an unregistered strategy that stays clear of the hold-out", () => {
    expect(describeTrialPreview(pv({ prereg: null, status: null, holdout_start: null }))).toBeNull();
    expect(describeTrialPreview(undefined)).toBeNull();
  });
  it("tells a pre-registered run how many trials it will add to the prereg", () => {
    const n = describeTrialPreview(pv({ new_trials: 9, trials_recorded: 12 }))!;
    expect(n.tone).toBe("info");
    expect(n.text).toContain("pr-x");
    expect(n.text).toContain("9 new trials");
    expect(n.text).toContain("12 already recorded");
  });
  it("a repeat of an earlier configuration adds none", () => {
    expect(describeTrialPreview(pv({ new_trials: 0 }))!.text).toContain("not counted again");
    expect(describeTrialPreview(pv({ new_trials: 1 }))!.text).toContain("1 new trial ");
  });
  it("a locked run shows the server's reason as critical", () => {
    const n = describeTrialPreview(pv({ locked: true, reads_holdout: true, reason: "locked until pr-x passes" }))!;
    expect(n).toMatchObject({ tone: "crit", text: "locked until pr-x passes" });
  });
  it("an allowed read of the hold-out is a warning that it is logged", () => {
    const n = describeTrialPreview(pv({ status: "passed", reads_holdout: true }))!;
    expect(n.tone).toBe("warn");
    expect(n.text).toContain("hold-out");
    expect(n.text).toContain("logged");
  });
  it("an unregistered run over the hold-out is allowed but flagged", () => {
    const n = describeTrialPreview(pv({ prereg: null, status: null, holdout_start: null, reads_holdout: true }))!;
    expect(n.tone).toBe("warn");
    expect(n.text).toContain("no pre-registration");
  });
});

describe("holdoutMax", () => {
  it("caps the TO date the day before an unpassed lock", () => {
    expect(holdoutMax({ prereg: "p", holdout_start: "2025-12-01", status: "open" } as never)).toBe("2025-11-30");
    expect(holdoutMax({ prereg: "p", holdout_start: "2026-03-01", status: "failed" } as never)).toBe("2026-02-28");
    expect(holdoutMax({ prereg: "p", holdout_start: "2025-01-01", status: "spent" } as never)).toBe("2024-12-31");
  });
  it("does not cap after a recorded pass, or for an unregistered strategy", () => {
    expect(holdoutMax({ prereg: "p", holdout_start: "2025-12-01", status: "passed" } as never)).toBeUndefined();
    expect(holdoutMax({ prereg: null, holdout_start: null, status: null } as never)).toBeUndefined();
    expect(holdoutMax(undefined)).toBeUndefined();
  });
});

describe("universeBadge", () => {
  it("marks a generated universe as locked and shows the version", () => {
    const b = universeBadge({ read_only: true, generated_by: "algod constituents-build", content_hash: "d7a7743174e9" } as never);
    expect(b).toMatchObject({ locked: true, version: "d7a77431" });
    expect(b.title).toContain("constituents-build");
  });
  it("a pasted universe is editable and has no version", () => {
    expect(universeBadge({ read_only: false, generated_by: null, content_hash: null } as never)).toMatchObject({ locked: false, version: null });
  });
});
