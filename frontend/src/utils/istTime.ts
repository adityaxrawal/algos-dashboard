const IST_TIME = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const IST_DATE = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit" });

/** HH:MM:SS in IST for an API (UTC) timestamp. */
export function fmtIstTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return "—";
  return IST_TIME.format(new Date(t));
}

/** The IST calendar date (YYYY-MM-DD) of a timestamp — the trading day. The UTC date is still "yesterday" until 05:30 IST. */
export function istDate(nowMs: number = Date.now()): string {
  return IST_DATE.format(new Date(nowMs));
}

const IST_DATETIME = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  second: "2-digit", hour12: false,
});

/** DD/MM/YYYY HH:MM:SS in IST for an API (UTC) timestamp; "—" when missing. One formatter for every F6 panel. */
export function fmtIstDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return "—";
  return IST_DATETIME.format(new Date(t)).replace(",", "");
}

/** The IST date `days` calendar days before the IST date of `nowMs` (YYYY-MM-DD). */
export function istDateDaysAgo(days: number, nowMs: number = Date.now()): string {
  const d = new Date(`${istDate(nowMs)}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - days);
  return d.toISOString().slice(0, 10);
}
