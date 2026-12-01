/**
 * NSE session clock for the Monitor right rail. IST wall-clock rules only: weekends are closed, exchange holidays are NOT
 * known here (the holiday calendar lives in Settings → Calendar), so on a holiday this shows the normal weekday hours.
 */

export type SessionState = "PRE-OPEN" | "OPEN" | "CLOSED";
export interface MarketSession {
  id: "EQ" | "FNO";
  label: string;
  state: SessionState;
  /** Minutes until the next state change today (null when closed for the rest of the day / weekend). */
  minutesToChange: number | null;
  next: "PRE-OPEN" | "OPEN" | "CLOSE" | null;
}

function istParts(nowMs: number): { day: number; mins: number } {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Kolkata",
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(new Date(nowMs));
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  const day = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].indexOf(get("weekday"));
  const hh = Number(get("hour")) % 24;
  return { day, mins: hh * 60 + Number(get("minute")) };
}

const HM = (h: number, m = 0) => h * 60 + m;

function build(id: MarketSession["id"], label: string, mins: number, weekend: boolean, preOpen: boolean): MarketSession {
  if (weekend) return { id, label, state: "CLOSED", minutesToChange: null, next: null };
  const pre = HM(9);
  const open = HM(9, 15);
  const close = HM(15, 30);
  if (preOpen && mins < pre) return { id, label, state: "CLOSED", minutesToChange: pre - mins, next: "PRE-OPEN" };
  if (preOpen && mins < open) return { id, label, state: "PRE-OPEN", minutesToChange: open - mins, next: "OPEN" };
  if (!preOpen && mins < open) return { id, label, state: "CLOSED", minutesToChange: open - mins, next: "OPEN" };
  if (mins < close) return { id, label, state: "OPEN", minutesToChange: close - mins, next: "CLOSE" };
  return { id, label, state: "CLOSED", minutesToChange: null, next: null };
}

export function marketSessions(nowMs: number = Date.now()): MarketSession[] {
  const { day, mins } = istParts(nowMs);
  const weekend = day === 0 || day === 6;
  return [build("EQ", "NSE EQUITY", mins, weekend, true), build("FNO", "NSE F&O", mins, weekend, false)];
}
