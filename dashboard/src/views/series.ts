/** Alt-data series names a run/deployment reads via ctx.series() (server: data/series.py NAME_RE). */
const NAME = /^[a-z0-9][a-z0-9_]{0,63}$/;

export const parseSeriesNames = (text: string): string[] => [...new Set(text.split(/[\s,]+/).map((s) => s.trim().toLowerCase()).filter(Boolean))];

export function seriesError(names: string[]): string | null {
  if (names.length > 20) return "At most 20 series per run";
  const bad = names.find((n) => !NAME.test(n));
  return bad ? `Series name "${bad}" must be lowercase letters, digits or _` : null;
}
