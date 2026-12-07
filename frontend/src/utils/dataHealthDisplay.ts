import type { CoverageStatus, HealthStatus } from "../api/v1";

export type Tone = "pos" | "amber" | "neg" | "muted" | "cyan";

const STATUS_TONE: Record<HealthStatus, Tone> = {
  green: "pos",
  amber: "amber",
  red: "neg",
  info: "cyan",
  missing: "muted",
};

export const statusTone = (s: HealthStatus): Tone => STATUS_TONE[s] ?? "muted";

export const STATUS_WORD: Record<HealthStatus, string> = {
  green: "CURRENT",
  amber: "1 DAY BEHIND",
  red: "STALE",
  missing: "NO DATA",
  info: "INFO",
};

export const COVERAGE_GLYPH: Record<CoverageStatus, { ch: string; tone: Tone; word: string }> = {
  ok: { ch: "●", tone: "pos", word: "stored" },
  no_session: { ch: "○", tone: "muted", word: "NSE served another day's file (market closed)" },
  not_published: { ch: "◌", tone: "amber", word: "not published (404)" },
  error: { ch: "✕", tone: "neg", word: "fetch error" },
  missing: { ch: "▲", tone: "neg", word: "trading day never fetched" },
  closed: { ch: "·", tone: "muted", word: "weekend / holiday" },
};
