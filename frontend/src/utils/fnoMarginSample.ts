import type { FnoMarginSample } from "../api/v1";

export interface SampleRow {
  underlying: string;
  futNrml: string;
  futMis: string;
  shortNrml: string;
  shortMis: string;
  misSame: string;
}

const pct = (x: number) => `${(x * 100).toFixed(2)} %`;

/** M26.5: one row per sampled underlying, rates as percentages; "MIS = NRML" says whether Dhan charges intraday less. */
export function sampleRows(s: FnoMarginSample | null | undefined): SampleRow[] {
  if (!s) return [];
  return Object.entries(s.underlyings)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([underlying, u]) => ({
      underlying,
      futNrml: pct(u.rates.futures.MARGIN),
      futMis: pct(u.rates.futures.INTRADAY),
      shortNrml: pct(u.rates.short_option.MARGIN),
      shortMis: pct(u.rates.short_option.INTRADAY),
      misSame: [u.mis_equals_nrml.futures ? "futures yes" : "futures NO", u.mis_equals_nrml.short_option ? "options yes" : "options NO"].join(" · "),
    }));
}
