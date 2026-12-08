import { describe, expect, it } from "vitest";
import type { FnoMarginSample } from "../../api/v1";
import { sampleRows } from "../fnoMarginSample";

const sample: FnoMarginSample = {
  date: "2026-12-10", sampled_at: null, in_session: true,
  underlyings: {
    NIFTY: { rates: { futures: { MARGIN: 0.1127, INTRADAY: 0.09 }, short_option: { MARGIN: 0.16, INTRADAY: 0.16 } },
      mis_equals_nrml: { futures: false, short_option: true }, spot: 25995, lot_size: 65, expiry: "2026-12-15" },
    BANKNIFTY: { rates: { futures: { MARGIN: 0.12, INTRADAY: 0.12 }, short_option: { MARGIN: 0.15, INTRADAY: 0.15 } },
      mis_equals_nrml: { futures: true, short_option: true }, spot: 1, lot_size: 30, expiry: "2026-12-29" },
  },
};

describe("sampleRows", () => {
  it("is empty without a sample", () => {
    expect(sampleRows(null)).toEqual([]);
  });
  it("lists underlyings alphabetically with percentages and the MIS check", () => {
    const rows = sampleRows(sample);
    expect(rows.map((r) => r.underlying)).toEqual(["BANKNIFTY", "NIFTY"]);
    expect(rows[1]).toMatchObject({ futNrml: "11.27 %", futMis: "9.00 %", shortNrml: "16.00 %", misSame: "futures NO · options yes" });
  });
});
