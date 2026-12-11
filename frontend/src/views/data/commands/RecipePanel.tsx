import { useState } from "react";
import type { DataCommand, DataRecipe } from "../../../api/v1";
import { recipeStepPreview } from "../../../utils/commandForm";

/** Centre, for a recipe: its steps (in order, one job; a failing step does not stop the rest) and RUN. */
export function RecipePanel({ r, commands, busy, onRun }: {
  r: DataRecipe; commands: DataCommand[]; busy: boolean; onRun: (confirm?: string) => void;
}) {
  const [typed, setTyped] = useState("");
  const ok = !busy && (!r.risky || typed.trim() === r.name);
  return (
    <div className="stack-sm" data-testid="recipe-panel">
      <div className="mono amber">make {r.name} <span className="muted">~{r.duration.replace(/^~/, "")}</span></div>
      <div className="muted fs-micro">{r.help}{r.report ? ` · log saved as data/reports/${r.report.replace("{today}", "<today>")}` : ""}</div>
      <ol className="mono fs-micro">{r.steps.map((s, i) => <li key={i}>{recipeStepPreview(commands.find((c) => c.name === s.command), s)}</li>)}</ol>
      <div className="muted fs-micro">{"{today}"} and {"{tomorrow}"} are filled in (IST) when it starts.</div>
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
