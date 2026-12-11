import { useState } from "react";
import type { DataRecipe } from "../../../api/v1";

function stepText(s: DataRecipe["steps"][number]): string {
  const parts = Object.entries(s.fields).map(([k, v]) => {
    const key = `--${k.replace(/_$/, "").replace(/_/g, "-")}`;
    if (v === true) return key;
    return `${key} ${Array.isArray(v) ? v.join(" ") : String(v)}`;
  });
  return ["algod", s.command, ...parts].join(" ") + (s.when_file ? `   (only if ${s.when_file} exists)` : "");
}

/** Centre, for a recipe: its steps (in order, one job; a failing step does not stop the rest) and RUN. */
export function RecipePanel({ r, busy, onRun }: { r: DataRecipe; busy: boolean; onRun: (confirm?: string) => void }) {
  const [typed, setTyped] = useState("");
  const ok = !busy && (!r.risky || typed.trim() === r.name);
  return (
    <div className="stack-sm" data-testid="recipe-panel">
      <div className="mono amber">make {r.name} <span className="muted">~{r.duration.replace(/^~/, "")}</span></div>
      <div className="muted fs-micro">{r.help}{r.report ? ` · log saved as data/reports/${r.report.replace("{today}", "<today>")}` : ""}</div>
      <ol className="mono fs-micro">{r.steps.map((s, i) => <li key={i}>{stepText(s)}</li>)}</ol>
      <div className="muted fs-micro">Positional values are shown as flags here; {"{today}"} is filled in when it starts.</div>
      {r.risky && (
        <label className="mono neg fs-micro">A step changes stored data. Type <code>{r.name}</code> to confirm:
          <input className="input u-w-220px" value={typed} onChange={(e) => setTyped(e.target.value)} />
        </label>
      )}
      <div><button className="btn btn-xs btn-pos" disabled={!ok} onClick={() => onRun(r.risky ? typed.trim() : undefined)}
        data-testid="run-recipe">RUN</button></div>
    </div>
  );
}
