import type { DataHealth, DatasetHealth } from "../api/v1";
import { fmtNum } from "./format";

/** The top-bar indicator: amber whenever anything monitored is red or amber (per the plan, not alarm-red), green otherwise. */
export function topBarHealth(h: DataHealth | undefined): { tone: "pos" | "amber" | "muted"; label: string; title: string } {
  if (!h) return { tone: "muted", label: "DATA —", title: "Data health unavailable" };
  const { red, amber } = h.summary;
  if (red.length === 1 && red[0] === "calendar" && amber.length === 0)
    return { tone: "amber", label: "CALENDAR ENDED", title: "The official NSE holiday list has ended: add the new year's circular" };
  if (red.length === 0 && amber.length === 1 && amber[0] === "calendar")
    return { tone: "amber", label: "CALENDAR ENDS SOON", title: "The official NSE holiday list ends within 30 days: add the next year's circular" };
  if (red.length > 0) return { tone: "amber", label: `DATA ${red.length} STALE`, title: `Stale or failed: ${red.join(", ")}` };
  if (amber.length > 0) return { tone: "amber", label: "DATA 1 DAY BEHIND", title: `Slightly behind: ${amber.join(", ")}` };
  return { tone: "pos", label: "DATA OK", title: "Every monitored dataset has the latest trading day" };
}

/** "3 days behind", "current", "—" for a dataset row. */
export function lagText(d: Pick<DatasetHealth, "lag_days" | "status" | "days_left">): string {
  if (d.days_left !== undefined) {
    const n = Math.abs(d.days_left);
    const days = `${n} day${n === 1 ? "" : "s"}`;
    return d.days_left >= 0 ? `ends in ${days}` : `ended ${days} ago`;
  }
  if (d.lag_days === null) return "—";
  if (d.lag_days === 0) return "current";
  return `${d.lag_days} trading day${d.lag_days === 1 ? "" : "s"} behind`;
}

/** Hours → "2d 5h left" / "5.5h left" / "expired". */
export function tokenLeft(hours: number | null | undefined): string {
  if (hours === null || hours === undefined) return "unknown";
  if (hours <= 0) return "expired";
  if (hours >= 48) return `${Math.floor(hours / 24)}d ${Math.round(hours % 24)}h left`;
  return `${hours.toFixed(1)}h left`;
}

/** Only NSE archive datasets have a coverage drill-down (the Dhan bar stores are one file per symbol). */
export const hasDrilldown = (d: DatasetHealth): boolean => d.group === "NSE" && d.id !== "press_releases";

/** Point-in-time universe rows (`universe_<name>`): members on the universe's last day, or null for other rows. */
export function universeLabel(d: Pick<DatasetHealth, "id" | "rows">): string | null {
  if (!d.id.startsWith("universe_")) return null;
  return `${fmtNum(d.rows ?? 0, 0)} members on the last day · rebuilt nightly`;
}
