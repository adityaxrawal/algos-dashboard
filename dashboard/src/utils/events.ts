export interface EventRow { date: string; type: string; label: string; source: string }

export const EVENT_TYPE_LABEL: Record<string, string> = {
  budget: "Union Budget", rbi_policy: "RBI policy", fomc: "FOMC", election: "Election result", other: "Other",
};

export const blankEvent = (): EventRow => ({ date: "", type: "other", label: "", source: "" });

export const sortEvents = (rows: EventRow[]): EventRow[] => [...rows].sort((a, b) => a.date.localeCompare(b.date) || a.type.localeCompare(b.type));

const key = (r: EventRow) => `${r.date}|${r.type}|${r.label}|${r.source}`;

/** True when the table differs from what is saved (row order does not count). */
export const eventsDirty = (saved: EventRow[], draft: EventRow[]): boolean =>
  JSON.stringify(sortEvents(saved).map(key)) !== JSON.stringify(sortEvents(draft).map(key));

/** Imported rows are added; one that has the same date and type as an existing row replaces it. */
export function mergeImported(current: EventRow[], imported: EventRow[]): EventRow[] {
  const by = new Map(current.map((r) => [`${r.date}|${r.type}`, r]));
  for (const r of imported) by.set(`${r.date}|${r.type}`, r);
  return sortEvents([...by.values()]);
}

/** The server's per-row rules, checked early so the problem shows next to the row. */
export function rowProblem(r: EventRow, all: EventRow[], index: number): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(r.date) || Number.isNaN(Date.parse(r.date))) return "date must be YYYY-MM-DD";
  if (!r.label.trim() || r.label.length > 120) return "label is required (max 120 characters)";
  if (r.source && !/^https?:\/\//.test(r.source)) return "source link must start with http(s)://";
  if (all.findIndex((o) => o.date === r.date && o.type === r.type) !== index) return "duplicate: same date and type already listed";
  return null;
}
