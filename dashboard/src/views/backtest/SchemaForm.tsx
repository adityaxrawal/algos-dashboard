import type { JsonSchemaProp } from "../../api/v1";

const formatNumberValue = (cur: unknown) => (cur == null ? "" : String(cur));
const parseNumberValue = (raw: string) => (raw === "" ? undefined : Number(raw));
const isNumericType = (type: string | undefined) => type === "integer" || type === "number";

function SchemaNumberInput({ p, cur, onSet }: { p: JsonSchemaProp; cur: unknown; onSet: (v: unknown) => void }) {
  return (
    <input
      className="input"
      type="number"
      step={p.type === "integer" ? 1 : "any"}
      min={p.minimum ?? p.exclusiveMinimum}
      max={p.maximum}
      value={formatNumberValue(cur)}
      onChange={(e) => onSet(parseNumberValue(e.target.value))}
    />
  );
}

function SchemaEnumInput({ options, value, onSet }: { options: unknown[]; value: string; onSet: (v: unknown) => void }) {
  return (
    <select className="select" value={value} onChange={(e) => onSet(e.target.value)}>
      {options.map((o) => <option key={String(o)} value={String(o)}>{String(o)}</option>)}
    </select>
  );
}

function SchemaScalarInput({ p, cur, strVal, onSet }: { p: JsonSchemaProp; cur: unknown; strVal: string; onSet: (v: unknown) => void }) {
  if (isNumericType(p.type)) return <SchemaNumberInput p={p} cur={cur} onSet={onSet} />;
  return <input className="input" value={strVal} onChange={(e) => onSet(e.target.value)} />;
}

function SchemaInput({ p, cur, onSet }: { p: JsonSchemaProp; cur: unknown; onSet: (v: unknown) => void }) {
  const strVal = String(cur ?? "");
  if (p.enum) return <SchemaEnumInput options={p.enum} value={strVal} onSet={onSet} />;
  if (p.type === "boolean") return <input type="checkbox" checked={Boolean(cur)} onChange={(e) => onSet(e.target.checked)} />;
  return <SchemaScalarInput p={p} cur={cur} strVal={strVal} onSet={onSet} />;
}

/** Renders strategy params from a JSON Schema (STR-03) — no strategy-specific UI code. */
export function SchemaForm({
  properties,
  value,
  onChange,
}: {
  properties: Record<string, JsonSchemaProp>;
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
}) {
  const set = (k: string, v: unknown) => onChange({ ...value, [k]: v });
  const entries = Object.entries(properties);
  if (entries.length === 0) return <div className="mono muted">NO STRATEGY PARAMETERS.</div>;
  return (
    <div className="config-form-grid">
      {entries.map(([key, p]) => (
        <label key={key} title={p.description} className="u-d-flex u-fd-column u-gap-3px">
          <span className="muted mono fs-micro">{(p.title ?? key).toUpperCase()}</span>
          <SchemaInput p={p} cur={value[key]} onSet={(v) => set(key, v)} />
        </label>
      ))}
    </div>
  );
}
