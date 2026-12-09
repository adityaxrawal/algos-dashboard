/**
 * NSE session clock for the Monitor right rail. Hours come from the backend calendar (holidays, Muhurat and other
 * special sessions); the IST weekday rules below are only the fallback when that call fails.
 */

import type { CalendarDay, MarketSession } from "./sessionTypes";

const IST_PARTS = new Intl.DateTimeFormat("en-US", {
  timeZone: "Asia/Kolkata",
  weekday: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function istParts(nowMs: number): { day: number; mins: number } {
  const parts = IST_PARTS.formatToParts(new Date(nowMs));
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  const day = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].indexOf(get("weekday"));
  const hh = Number(get("hour")) % 24;
  return { day, mins: hh * 60 + Number(get("minute")) };
}

const HM = (h: number, m = 0) => h * 60 + m;

function resolveSessionState(
  id: MarketSession["id"],
  label: string,
  mins: number,
  pre: number | null,
  open: number,
  close: number,
): MarketSession {
  if (pre !== null && mins < pre) return { id, label, state: "CLOSED", minutesToChange: pre - mins, next: "PRE-OPEN" };
  if (pre !== null && mins < open) return { id, label, state: "PRE-OPEN", minutesToChange: open - mins, next: "OPEN" };
  if (mins < open) return { id, label, state: "CLOSED", minutesToChange: open - mins, next: "OPEN" };
  if (mins < close) return { id, label, state: "OPEN", minutesToChange: close - mins, next: "CLOSE" };
  return { id, label, state: "CLOSED", minutesToChange: null, next: null };
}

function build(id: MarketSession["id"], label: string, mins: number, weekend: boolean, preOpen: boolean): MarketSession {
  if (weekend) return { id, label, state: "CLOSED", minutesToChange: null, next: null };
  return resolveSessionState(id, label, mins, preOpen ? HM(9) : null, HM(9, 15), HM(15, 30));
}

const toMins = (hhmm: string) => HM(Number(hhmm.slice(0, 2)), Number(hhmm.slice(3, 5)));

function fromCalendar(id: MarketSession["id"], label: string, mins: number, d: CalendarDay): MarketSession {
  if (!d.is_trading_day || !d.open || !d.close) return { id, label, state: "CLOSED", minutesToChange: null, next: null };
  const pre = id === "EQ" && d.pre_open ? toMins(d.pre_open) : null;
  return resolveSessionState(id, label, mins, pre, toMins(d.open), toMins(d.close));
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
