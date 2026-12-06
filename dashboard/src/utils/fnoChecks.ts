import type { CheckStatus, SpreadBucket } from "../api/v1";

export const CHECK_WORD: Record<CheckStatus, string> = {
  pass: "PASS", warn: "PASS WITH NOTES", fail: "FAIL", partial: "PARTIAL", none: "NOT RUN", unreadable: "UNREADABLE",
};
export const checkTone = (s: CheckStatus): "pos" | "amber" | "neg" | "muted" => (s === "pass" ? "pos" : s === "fail" || s === "unreadable" ? "neg" : s === "none" ? "muted" : "amber");

/** Moneyness rows in strike order (ITM … ATM … OTM), the "all" bucket last. */
export function spreadRows(by: Record<string, SpreadBucket>): { label: string; b: SpreadBucket }[] {
  return Object.entries(by)
    .sort(([a], [b]) => (a === "all" ? 1 : b === "all" ? -1 : Number(a) - Number(b)))
    .map(([k, b]) => ({ label: k === "all" ? "ALL" : Number(k) === 0 ? "ATM" : Number(k) > 0 ? `OTM +${k}` : `ITM ${k}`, b }));
}

/** How old a spread measurement is, and whether it is stale enough to distrust as a cost input. */
export function spreadAge(ageDays: number): { text: string; stale: boolean } {
  return { text: ageDays === 0 ? "measured today" : `measured ${ageDays} day${ageDays === 1 ? "" : "s"} ago`, stale: ageDays > 30 };
}
