import { useEffect, useState } from "react";
import type { CommandArg, CommandContext, DataCommand } from "../../../api/v1";
import { Badge } from "../../../components/ui";
import {
  argvPreview, canRun, initialValues, isRisky, missingRequired, precheckHint, toFields, type FormValue, type FormValues,
} from "../../../utils/commandForm";

function label(a: CommandArg): string {
  return a.positional ? `<${a.name.replace(/_$/, "")}>` : (a.flag ?? a.name);
}

function placeholder(a: CommandArg): string {
  if (a.default === null || a.default === undefined) return a.kind === "date" ? "YYYY-MM-DD" : "";
  return `default ${Array.isArray(a.default) ? a.default.join(" ") : String(a.default)}`;
}

function Input({ a, value, onChange }: { a: CommandArg; value: FormValue; onChange: (v: FormValue) => void }) {
  const id = `arg-${a.name}`;
  if (a.kind === "bool") {
    return <input id={id} type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} />;
  }
  if (a.multiple && a.choices) {
    const ticked = Array.isArray(value) ? value : [];
    return (
      <span className="row u-gap-6px u-fw-wrap" id={id}>
        {a.choices.map((c) => (
          <label key={c} className="mono fs-micro">
            <input type="checkbox" checked={ticked.includes(c)}
              onChange={(e) => onChange(e.target.checked ? a.choices!.filter((x) => x === c || ticked.includes(x)) : ticked.filter((x) => x !== c))} /> {c}
          </label>
        ))}
      </span>
    );
  }
  if (a.choices) {
    return (
      <select id={id} className="select u-w-220px" value={String(value)} onChange={(e) => onChange(e.target.value)}>
        <option value="">{placeholder(a) || "—"}</option>
        {a.choices.map((c) => <option key={c} value={c}>{c}</option>)}
      </select>
    );
  }
  if (a.multiple) {
    return <textarea id={id} className="textarea u-w-340px" rows={3} value={String(value)} placeholder={placeholder(a) || "one per line"}
      onChange={(e) => onChange(e.target.value)} />;
  }
  return (
    <input id={id} className="input u-w-220px" type={a.kind === "date" ? "date" : "text"}
      inputMode={a.kind === "int" || a.kind === "float" ? "decimal" : undefined}
      value={String(value)} placeholder={placeholder(a)} onChange={(e) => onChange(e.target.value)} />
  );
}

function Field({ a, value, onChange }: { a: CommandArg; value: FormValue; onChange: (v: FormValue) => void }) {
  const range = a.min !== null && a.max !== null ? ` (${a.min}–${a.max})` : "";
  return (
    <div className="u-mb-6px">
      <label className="mono fs-micro u-d-block" htmlFor={`arg-${a.name}`}>
        {label(a)}{a.required && <span className="neg"> *</span>} <span className="muted">{a.kind}{range}</span>
      </label>
      <Input a={a} value={value} onChange={onChange} />
      {a.help && <div className="muted fs-micro">{a.help}</div>}
    </div>
  );
}

/** Centre: the form generated from the command's schema, the exact argv, DRY RUN where the command has one, and the
 *  typed confirmation for risky ones. */
export function CommandForm({ cmd, ctx, prefill, prefillNonce, busy, onRun }: {
  cmd: DataCommand; ctx: CommandContext; prefill: Record<string, unknown> | null; prefillNonce: number; busy: boolean;
  onRun: (fields: Record<string, unknown>, confirm?: string) => void;
}) {
  const [values, setValues] = useState<FormValues>(() => initialValues(cmd, prefill ?? {}));
  const [typed, setTyped] = useState("");
  useEffect(() => {
    setValues(initialValues(cmd, prefill ?? {}));
    setTyped("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cmd.name, prefillNonce]);
  const shown = cmd.args.filter((a) => a.name !== "dry_run");
  const fields = toFields(cmd, values);
  const risky = isRisky(cmd, fields);
  const hint = precheckHint(cmd, fields, ctx);
  const missing = missingRequired(cmd, fields);
  const ok = canRun(cmd, fields, typed) && !busy;
  return (
    <div className="stack-sm" data-testid="command-form">
      <div className="row u-gap-6px u-fw-wrap">
        <span className="mono amber">algod {cmd.name}</span>
        <Badge tone="muted">{cmd.group}</Badge>
        {cmd.read_only && <Badge tone="muted">READ-ONLY</Badge>}
        {cmd.lock === "bulk" && <Badge tone="amber" title="Holds the Dhan bulk-fetch lock">BULK LOCK</Badge>}
        {cmd.needs_token && <Badge tone="cyan">DHAN TOKEN</Badge>}
        {cmd.market_hours && <Badge tone="amber">MARKET HOURS</Badge>}
      </div>
      <div className="muted fs-micro">{cmd.help}{cmd.automated ? ` · runs by itself: ${cmd.automated}` : ""}</div>
      {shown.length === 0 && <div className="mono muted fs-micro">No arguments.</div>}
      {shown.map((a) => (
        <Field key={a.name} a={a} value={values[a.name]} onChange={(v) => setValues({ ...values, [a.name]: v })} />
      ))}
      <pre className="mono fs-micro u-ws-nowrap u-ov-auto" data-testid="argv-preview">{argvPreview(cmd, fields)}</pre>
      {missing.length > 0 && <div className="mono neg fs-micro">Required: {missing.join(", ")}</div>}
      {hint && <div className="mono amber fs-micro" data-testid="precheck-hint">{hint}</div>}
      {risky && (
        <label className="mono neg fs-micro">This changes stored data and is audited. Type <code>{cmd.name}</code> to confirm:
          <input className="input u-w-220px" value={typed} onChange={(e) => setTyped(e.target.value)} data-testid="confirm-input" />
        </label>
      )}
      <div className="row u-gap-6px">
        <button className={`btn btn-xs ${risky ? "btn-neg" : "btn-pos"}`} disabled={!ok} data-testid="run-command"
          onClick={() => onRun(fields, risky ? typed.trim() : undefined)}>RUN</button>
        {cmd.dry_run && (
          <button className="btn btn-xs" disabled={busy || missing.length > 0} data-testid="dry-run-command"
            onClick={() => onRun({ ...fields, dry_run: true })}>DRY RUN</button>
        )}
      </div>
    </div>
  );
}
