import { decSign } from "../../utils/decimal";

export type Tone = "pos" | "neg" | "zero" | "muted";

/** Colour semantics: green/red only ever mean the sign of a number. */
export function toneOf(v: string | number | null | undefined): Tone {
  const s = decSign(v);
  if (s === null) return "muted";
  return s > 0 ? "pos" : s < 0 ? "neg" : "zero";
}
