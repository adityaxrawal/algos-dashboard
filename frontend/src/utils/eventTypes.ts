export interface EventRow {
  date: string;
  type: string;
  label: string;
  source: string;
}

export const EVENT_TYPE_LABEL: Record<string, string> = {
  budget: "Union Budget",
  rbi_policy: "RBI policy",
  fomc: "FOMC",
  election: "Election result",
  other: "Other",
};

export const blankEvent = (): EventRow => ({ date: "", type: "other", label: "", source: "" });
