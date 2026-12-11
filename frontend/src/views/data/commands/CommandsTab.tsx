import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../../api/errors";
import { v1, type CommandRun } from "../../../api/v1";
import { ErrorCard } from "../../../components/terminal/QueryStates";
import { Badge, HCell, HGrid, Panel } from "../../../components/ui";
import { useCommandConsole } from "../../../store/commandConsole";
import { useTerminalStore } from "../../../store/terminalStore";
import { CommandForm } from "./CommandForm";
import { CommandList, RecipeBar } from "./CommandList";
import { RecipePanel } from "./RecipePanel";
import { RunConsole } from "./RunConsole";
import { RunHistory } from "./RunHistory";

export const COMMANDS_KEY = ["v1", "data-commands"] as const;

function ContextLine({ ctx }: { ctx: NonNullable<ReturnType<typeof useCommands>["data"]>["context"] }) {
  return (
    <div className="row u-gap-6px u-fw-wrap mono fs-micro" data-testid="command-context">
      <Badge tone={ctx.market_open ? "pos" : "muted"}>MARKET {ctx.market_open ? "OPEN" : "CLOSED"}</Badge>
      <Badge tone={ctx.nightly_running ? "amber" : "muted"}>NIGHTLY {ctx.nightly_running ? "RUNNING" : "IDLE"}</Badge>
      <Badge tone={ctx.bulk_lock_holder ? "amber" : "muted"} title={ctx.bulk_lock_holder ?? "free"}>
        BULK LOCK {ctx.bulk_lock_holder ? "HELD" : "FREE"}</Badge>
      <Badge tone={!ctx.token.configured || ctx.token.valid === false ? "neg" : "pos"}>
        TOKEN {!ctx.token.configured ? "MISSING" : ctx.token.valid === false ? "EXPIRED" : "OK"}</Badge>
    </div>
  );
}

function useCommands() {
  return useQuery({ queryKey: COMMANDS_KEY, queryFn: v1.dataCommands, refetchInterval: 5000 });
}

/** F6 → COMMANDS (M33.6): every data command and `make` recipe, runnable from here. Left: the list; centre: the form;
 *  right: the run console; bottom: history and 7-day metrics. Runs are detached: they survive a server restart. */
export function CommandsTab() {
  const qc = useQueryClient();
  const showToast = useTerminalStore((s) => s.showToast);
  const { selection, prefill, prefillNonce, runId, open, showRun } = useCommandConsole();
  const q = useCommands();
  const started = (r: CommandRun) => {
    showToast(`Started ${r.preview.length > 1 ? `make ${r.command}` : r.preview[0]}`, "ok");
    showRun(r.job_id);
    void qc.invalidateQueries({ queryKey: COMMANDS_KEY });
    void qc.invalidateQueries({ queryKey: ["v1", "data-command-runs"] });
  };
  const onErr = (e: unknown) => showToast(formatError(e), "err");
  const runCmd = useMutation({
    mutationFn: (a: { name: string; fields: Record<string, unknown>; confirm?: string }) =>
      v1.runDataCommand(a.name, { fields: a.fields, ...(a.confirm ? { confirm: a.confirm } : {}) }),
    onSuccess: started, onError: onErr,
  });
  const runRecipe = useMutation({
    mutationFn: (a: { name: string; confirm?: string }) => v1.runDataRecipe(a.name, a.confirm),
    onSuccess: started, onError: onErr,
  });

  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const data = q.data;
  if (!data) return <div className="mono muted">Loading commands…</div>;
  const cmd = selection?.kind === "command" ? data.commands.find((c) => c.name === selection.name) : undefined;
  const recipe = selection?.kind === "recipe" ? data.recipes.find((r) => r.name === selection.name) : undefined;
  const busy = runCmd.isPending || runRecipe.isPending;
  const consoleId = runId ?? cmd?.active_job ?? recipe?.active_job ?? null;

  return (
    <HGrid data-testid="commands-tab">
      <HCell span={12}>
        <div className="stack-sm">
          <RecipeBar data={data} selection={selection} onSelect={(name) => { open({ kind: "recipe", name }); showRun(null); }} />
          <ContextLine ctx={data.context} />
        </div>
      </HCell>
      <HCell span={3}>
        <Panel title="COMMANDS">
          <CommandList data={data} selection={selection} onSelect={(name) => { open({ kind: "command", name }); showRun(null); }} />
        </Panel>
      </HCell>
      <HCell span={4}>
        <Panel title={recipe ? "RECIPE" : "FORM"}>
          {cmd && <CommandForm cmd={cmd} ctx={data.context} prefill={prefill} prefillNonce={prefillNonce} busy={busy}
            onRun={(fields, confirm) => runCmd.mutate({ name: cmd.name, fields, confirm })} />}
          {recipe && <RecipePanel key={recipe.name} r={recipe} commands={data.commands} busy={busy} onRun={(confirm) => runRecipe.mutate({ name: recipe.name, confirm })} />}
          {!cmd && !recipe && <div className="mono muted fs-micro">Pick a command or a recipe.</div>}
        </Panel>
      </HCell>
      <HCell span={5}>
        <Panel title="RUN"><RunConsole runId={consoleId} /></Panel>
      </HCell>
      <RunHistory command={selection?.name ?? null} onOpen={showRun} />
    </HGrid>
  );
}
