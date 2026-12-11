import type { DataCommand, DataCommandsResp, DataRecipe } from "../../../api/v1";
import { Badge } from "../../../components/ui";
import { useNow } from "../../../hooks/useNow";
import type { Selection } from "../../../store/commandConsole";
import { ageText, runTone } from "../../../utils/commandRun";

function LastRun({ run }: { run: DataCommand["last_run"] }) {
  const now = useNow(30_000);
  if (!run) return <span className="muted fs-micro">never run</span>;
  return (
    <span title={`${run.source === "ledger" ? "data_runs ledger" : "dashboard run"} · exit ${run.exit_code ?? "—"}`}>
      <Badge tone={runTone(run.state)}>{run.state.toUpperCase()}</Badge>{" "}
      <span className="muted fs-micro">{ageText(run.started_at, now)}</span>
    </span>
  );
}

function Item({ c, selected, onSelect }: { c: DataCommand; selected: boolean; onSelect: () => void }) {
  return (
    <li>
      <button className={`btn btn-xs u-w-100 u-ta-left${selected ? " btn-pos" : ""}`} onClick={onSelect} aria-pressed={selected}
        data-testid={`cmd-${c.name}`} title={c.help}>
        <span className="mono">{c.name}</span>
      </button>
      <div className="row u-gap-4px u-fw-wrap fs-micro u-mb-4px">
        <Badge tone={c.source === "Dhan" ? "cyan" : c.source === "NSE" ? "amber" : "muted"}>{c.source}</Badge>
        <span className="muted">~{c.duration.replace(/^~/, "")}</span>
        {c.automated && <Badge tone="muted" title={`Runs by itself: ${c.automated}`}>AUTO</Badge>}
        {c.risk === "confirm" && <Badge tone="neg" title="Changes stored data: needs the typed name">RISKY</Badge>}
        {c.active_job && <Badge tone="cyan">RUNNING</Badge>}
        <LastRun run={c.last_run} />
      </div>
    </li>
  );
}

function RecipeItem({ r, selected, onSelect }: { r: DataRecipe; selected: boolean; onSelect: () => void }) {
  return (
    <button className={`btn btn-xs${selected ? " btn-pos" : ""}`} onClick={onSelect} aria-pressed={selected} title={r.help}
      data-testid={`recipe-${r.name}`}>
      make {r.name} <span className="muted">~{r.duration.replace(/^~/, "")}</span>
      {r.active_job && <> <Badge tone="cyan">RUNNING</Badge></>}
    </button>
  );
}

/** Recipes (the `make data-*` targets), shown above the commands. */
export function RecipeBar({ data, selection, onSelect }: { data: DataCommandsResp; selection: Selection; onSelect: (r: string) => void }) {
  return (
    <div className="row u-gap-6px u-fw-wrap" data-testid="recipes">
      <span className="mono amber fs-micro">RECIPES</span>
      {data.recipes.map((r) => (
        <RecipeItem key={r.name} r={r} selected={selection?.kind === "recipe" && selection.name === r.name} onSelect={() => onSelect(r.name)} />
      ))}
    </div>
  );
}

/** Left: every command by group, with source, typical duration, automated, risk and its last run. */
export function CommandList({ data, selection, onSelect }: { data: DataCommandsResp; selection: Selection; onSelect: (c: string) => void }) {
  return (
    <div className="stack-sm u-maxh-40vh u-ovy-auto" data-testid="command-list">
      {data.groups.map((g) => (
        <section key={g}>
          <div className="mono amber fs-micro u-mb-4px">{g.toUpperCase()}</div>
          <ul className="u-m-0 u-p-0" style={{ listStyle: "none" }}>
            {data.commands.filter((c) => c.group === g).map((c) => (
              <Item key={c.name} c={c} selected={selection?.kind === "command" && selection.name === c.name} onSelect={() => onSelect(c.name)} />
            ))}
          </ul>
        </section>
      ))}
      <details className="mono fs-micro muted">
        <summary>Not runnable here ({data.excluded.length})</summary>
        <ul>{data.excluded.map((e) => <li key={e.name}><code>{e.name}</code>: {e.reason}</li>)}</ul>
      </details>
    </div>
  );
}
