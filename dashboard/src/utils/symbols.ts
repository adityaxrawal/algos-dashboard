/** Symbol list parsing helpers. */

/** "tcs, INFY wipro" → ["TCS","INFY","WIPRO"] (upper-cased, de-duplicated, order kept). */
export function parseSymbols(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).map((s) => s.trim().toUpperCase()).filter(Boolean))];
}
