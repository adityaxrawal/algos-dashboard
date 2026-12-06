import type { Significance } from "./researchTypes";

/** Plain-language read of the overfitting statistics for the winner. */
export function verdict(o: Significance | null | undefined): { level: "good" | "warn" | "bad"; text: string } {
  if (!o) return { level: "warn", text: "Not enough trials or bars for significance statistics — treat the winner as unproven." };
  const reasons: string[] = [];
  const dsr = o.deflated_sharpe;
  const bad = dsr < 0.5 || ((o.pbo ?? 0) > 0.5 && dsr < 0.95);
  if (dsr < 0.5) reasons.push(`Deflated Sharpe ${dsr.toFixed(2)} — after accounting for the number of trials the edge is not distinguishable from luck`);
  else if (dsr < 0.95) reasons.push(`Deflated Sharpe ${dsr.toFixed(2)} — below the 0.95 bar`);
  if (o.pbo !== null && o.pbo > 0.3) reasons.push(`PBO ${(o.pbo * 100).toFixed(0)}% — the in-sample winner often loses out-of-sample`);
  if (o.plateau_score !== null && o.plateau_score < 0.5) reasons.push(`plateau ${o.plateau_score.toFixed(2)} — the winner is a spike, neighbouring parameters do much worse`);
  const good = dsr >= 0.95 && (o.pbo === null || o.pbo <= 0.3) && (o.plateau_score === null || o.plateau_score >= 0.5);
  if (good) return { level: "good", text: `Deflated Sharpe ${dsr.toFixed(2)}, low overfitting probability — passes the screen (still confirm out-of-sample and in paper).` };
  return { level: bad ? "bad" : "warn", text: reasons.join("; ") + "." };
}
