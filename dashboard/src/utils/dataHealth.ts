import type { CoverageStatus, DataHealth, DatasetHealth, HealthStatus } from "../api/v1";

export type Tone = "pos" | "amber" | "neg" | "muted" | "cyan";

export const statusTone = (s: HealthStatus): Tone => (s === "green" ? "pos" : s === "amber" ? "amber" : s === "red" ? "neg" : s === "info" ? "cyan" : "muted");

export const STATUS_WORD: Record<HealthStatus, string> = { green: "CURRENT", amber: "1 DAY BEHIND", red: "STALE", missing: "NO DATA", info: "INFO" };

/** The top-bar indicator: amber whenever anything monitored is red or amber (per the plan, not alarm-red), green otherwise. */
export function topBarHealth(h: DataHealth | undefined): { tone: "pos" | "amber" | "muted"; label: string; title: string } {
  if (!h) return { tone: "muted", label: "DATA —", title: "Data health unavailable" };
  const { red, amber } = h.summary;
  if (red.length > 0) return { tone: "amber", label: `DATA ${red.length} STALE`, title: `Stale or failed: ${red.join(", ")}` };
  if (amber.length > 0) return { tone: "amber", label: "DATA 1 DAY BEHIND", title: `Slightly behind: ${amber.join(", ")}` };
  return { tone: "pos", label: "DATA OK", title: "Every monitored dataset has the latest trading day" };
}

/** "3 days behind", "current", "—" for a dataset row. */
export function lagText(d: Pick<DatasetHealth, "lag_days" | "status">): string {
  if (d.lag_days === null) return "—";
  if (d.lag_days === 0) return "current";
  return `${d.lag_days} trading day${d.lag_days === 1 ? "" : "s"} behind`;
}

export const COVERAGE_GLYPH: Record<CoverageStatus, { ch: string; tone: Tone; word: string }> = {
  ok: { ch: "●", tone: "pos", word: "stored" },
  no_session: { ch: "○", tone: "muted", word: "NSE served another day's file (market closed)" },
  not_published: { ch: "◌", tone: "amber", word: "not published (404)" },
  error: { ch: "✕", tone: "neg", word: "fetch error" },
  missing: { ch: "▲", tone: "neg", word: "trading day never fetched" },
  closed: { ch: "·", tone: "muted", word: "weekend / holiday" },
};

/** Hours → "2d 5h left" / "5.5h left" / "expired". */
export function tokenLeft(hours: number | null | undefined): string {
  if (hours === null || hours === undefined) return "unknown";
  if (hours <= 0) return "expired";
  if (hours >= 48) return `${Math.floor(hours / 24)}d ${Math.round(hours % 24)}h left`;
  return `${hours.toFixed(1)}h left`;
}

/** Only NSE archive datasets have a coverage drill-down (the Dhan bar stores are one file per symbol). */
export const hasDrilldown = (d: DatasetHealth): boolean => d.group === "NSE" && d.id !== "press_releases";
