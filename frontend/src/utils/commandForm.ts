import type { CommandArg, CommandContext, DataCommand, RecipeStep } from "../api/v1";

/** M33.6: the COMMANDS form is generated from the command's argparse schema (CMD-01). Values are kept as the inputs
 *  hold them (text, a tick, ticked choices) and turned into the API's `fields` only on RUN; the server validates
 *  again and is the authority. */
export type FormValue = string | boolean | string[];
export type FormValues = Record<string, FormValue>;

function fromPrefill(a: CommandArg, v: unknown): FormValue {
  if (a.kind === "bool") return v === true;
  if (a.multiple) {
    const list = Array.isArray(v) ? v.map(String) : v === undefined || v === null || v === "" ? [] : [String(v)];
    return a.choices ? list : list.join("\n");
  }
  return v === undefined || v === null ? "" : String(v);
}

/** Empty inputs (the command's own defaults apply), or the prefill (a FIX shortcut, a recipe step). */
export function initialValues(cmd: DataCommand, prefill: Record<string, unknown> = {}): FormValues {
  const out: FormValues = {};
  for (const a of cmd.args) out[a.name] = fromPrefill(a, prefill[a.name]);
  return out;
}

const NUM = /^-?\d+(\.\d+)?$/;

function scalar(a: CommandArg, s: string): unknown {
  const t = s.trim();
  if ((a.kind === "int" || a.kind === "float") && NUM.test(t)) return Number(t);
  return t;
}

/** Form values -> API `fields`: empty inputs left out, numbers as numbers, one list item per line. */
export function toFields(cmd: DataCommand, values: FormValues): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const a of cmd.args) {
    const v = values[a.name];
    if (a.kind === "bool") {
      if (v === true) out[a.name] = true;
      continue;
    }
    if (a.multiple) {
      const list = Array.isArray(v) ? v : String(v ?? "").split("\n");
      const items = list.map((x) => x.trim()).filter(Boolean).map((x) => scalar(a, x));
      if (items.length) out[a.name] = items;
      continue;
    }
    const s = typeof v === "string" ? v : "";
    if (s.trim() !== "") out[a.name] = scalar(a, s);
  }
  return out;
}

/** Required inputs that are still empty. */
export function missingRequired(cmd: DataCommand, fields: Record<string, unknown>): string[] {
  return cmd.args.filter((a) => a.required && fields[a.name] === undefined).map((a) => a.name);
}

const SAFE = /^[\w@%+=:,./-]+$/;
function quote(s: string): string {
  return SAFE.test(s) ? s : `'${s.replace(/'/g, `'"'"'`)}'`;
}

/** What will run, in the server's order: `algod <name> <positionals> <options>` (shell-quoted for reading only). */
export function argvPreview(cmd: DataCommand, fields: Record<string, unknown>): string {
  const pos: string[] = [];
  const opts: string[] = [];
  for (const a of cmd.args) {
    const v = fields[a.name];
    if (v === undefined) continue;
    if (a.kind === "bool") {
      if (v === true && a.flag) opts.push(a.flag);
      continue;
    }
    const vals = (Array.isArray(v) ? v : [v]).map(String);
    if (a.positional) pos.push(...vals);
    else if (a.flag) opts.push(a.flag, ...vals);
  }
  return ["algod", cmd.name, ...pos, ...opts].map(quote).join(" ");
}

/** A recipe step as the command line it runs (positionals bare, as `argvPreview`); `{today}` / `{tomorrow}` stay as
 *  they are: the server fills them in when the recipe starts. Without the command's schema, every field reads as a flag. */
export function recipeStepPreview(cmd: DataCommand | undefined, step: RecipeStep): string {
  const when = step.when_file ? `   (only if ${step.when_file} exists)` : "";
  if (cmd) return argvPreview(cmd, step.fields).replace(/'(\{to(?:day|morrow)\})'/g, "$1") + when;
  const parts = Object.entries(step.fields).flatMap(([k, v]) => {
    const key = `--${k.replace(/_$/, "").replace(/_/g, "-")}`;
    if (v === true) return [key];
    return [key, ...(Array.isArray(v) ? v : [v]).map(String)];
  });
  return ["algod", step.command, ...parts].join(" ") + when;
}

function matches(when: Record<string, string[]> | null, fields: Record<string, unknown>): boolean {
  if (!when) return true;
  return Object.entries(when).some(([k, vals]) => vals.includes(String(fields[k])));
}

/** Needs the typed command name (and is audited) with these fields. */
export function isRisky(cmd: DataCommand, fields: Record<string, unknown>): boolean {
  return cmd.risk === "confirm" && matches(cmd.risk_when, fields);
}

export function needsMarket(cmd: DataCommand, fields: Record<string, unknown>): boolean {
  return cmd.market_hours && matches(cmd.market_hours_when, fields);
}

/** RUN is allowed: nothing required is empty, and a risky run has its name typed. */
export function canRun(cmd: DataCommand, fields: Record<string, unknown>, typed: string): boolean {
  if (missingRequired(cmd, fields).length) return false;
  return !isRisky(cmd, fields) || typed.trim() === cmd.name;
}

/** Why the server would refuse this run now (the same pre-checks; the server still decides), or null. */
export function precheckHint(cmd: DataCommand, fields: Record<string, unknown>, ctx: CommandContext): string | null {
  const dry = fields.dry_run === true;
  if (ctx.active[cmd.name]) return `${cmd.name} is already running from the dashboard`;
  if (!dry && !cmd.read_only && ctx.nightly_running) return "the nightly run is in progress: only read-only checks may run";
  if (!dry && cmd.lock === "bulk" && ctx.bulk_lock_holder) return `${ctx.bulk_lock_holder} holds the Dhan bulk-fetch lock`;
  if (needsMarket(cmd, fields) && fields.force !== true && !ctx.market_open) {
    return "the market is closed: tick 'force' to run it anyway";
  }
  if (cmd.needs_token && !ctx.token.configured) return "no Dhan token is configured";
  if (cmd.needs_token && ctx.token.valid === false) return "the Dhan token has expired: renew it first";
  return null;
}
