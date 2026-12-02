/** HH:MM:SS in IST for an API (UTC) timestamp. */
export function fmtIstTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return "—";
  return new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(t));
}

/** The IST calendar date (YYYY-MM-DD) of a timestamp — the trading day. The UTC date is still "yesterday" until 05:30 IST. */
export function istDate(nowMs: number = Date.now()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(nowMs));
}
