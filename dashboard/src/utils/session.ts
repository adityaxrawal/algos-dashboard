/**
 * NSE session clock for the Monitor right rail. Hours come from the backend calendar (holidays, Muhurat and other
 * special sessions); the IST weekday rules below are only the fallback when that call fails.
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

/** The server's calendar facts for one IST date (`GET /market/session`). */
export interface CalendarDay {
  date: string;
  is_trading_day: boolean;
  special: boolean;
  reason: string;
  pre_open: string | null;
  open: string | null;
  close: string | null;
}

const toMins = (hhmm: string) => HM(Number(hhmm.slice(0, 2)), Number(hhmm.slice(3, 5)));

function fromCalendar(id: MarketSession["id"], label: string, mins: number, d: CalendarDay): MarketSession {
  if (!d.is_trading_day || !d.open || !d.close) return { id, label, state: "CLOSED", minutesToChange: null, next: null };
  const pre = id === "EQ" && d.pre_open ? toMins(d.pre_open) : null;
  const open = toMins(d.open);
  const close = toMins(d.close);
  if (pre !== null && mins < pre) return { id, label, state: "CLOSED", minutesToChange: pre - mins, next: "PRE-OPEN" };
  if (pre !== null && mins < open) return { id, label, state: "PRE-OPEN", minutesToChange: open - mins, next: "OPEN" };
  if (mins < open) return { id, label, state: "CLOSED", minutesToChange: open - mins, next: "OPEN" };
  if (mins < close) return { id, label, state: "OPEN", minutesToChange: close - mins, next: "CLOSE" };
  return { id, label, state: "CLOSED", minutesToChange: null, next: null };
}

/**
 * Sessions at `nowMs`. With the server's calendar day (holidays, Muhurat) the hours come from it; without it (call
 * failed) the weekday rules apply and callers show "calendar unavailable".
 */
export function marketSessions(nowMs: number = Date.now(), cal?: CalendarDay | null): MarketSession[] {
  const { day, mins } = istParts(nowMs);
  if (cal) return [fromCalendar("EQ", "NSE EQUITY", mins, cal), fromCalendar("FNO", "NSE F&O", mins, cal)];
  const weekend = day === 0 || day === 6;
  return [build("EQ", "NSE EQUITY", mins, weekend, true), build("FNO", "NSE F&O", mins, weekend, false)];
}

/** IST calendar date (YYYY-MM-DD) of an instant — the key for the calendar query. */
export function istDate(nowMs: number): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date(nowMs));
}
