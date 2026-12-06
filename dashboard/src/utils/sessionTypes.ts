export type SessionState = "PRE-OPEN" | "OPEN" | "CLOSED";

export interface MarketSession {
  id: "EQ" | "FNO";
  label: string;
  state: SessionState;
  /** Minutes until the next state change today (null when closed for the rest of the day / weekend). */
  minutesToChange: number | null;
  next: "PRE-OPEN" | "OPEN" | "CLOSE" | null;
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
