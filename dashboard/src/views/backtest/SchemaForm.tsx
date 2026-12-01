import type { JsonSchemaProp } from "../../api/v1";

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
      {entries.map(([key, p]) => {
        const label = (p.title ?? key).toUpperCase();
        const cur = value[key];
        let input;
        if (p.enum) {
          input = (
            <select className="select" value={String(cur ?? "")} onChange={(e) => set(key, e.target.value)}>
              {p.enum.map((o) => (
                <option key={String(o)} value={String(o)}>{String(o)}</option>
              ))}
            </select>
          );
        } else if (p.type === "boolean") {
          input = <input type="checkbox" checked={Boolean(cur)} onChange={(e) => set(key, e.target.checked)} />;
        } else if (p.type === "integer" || p.type === "number") {
          input = (
            <input
              className="input"
              type="number"
              step={p.type === "integer" ? 1 : "any"}
              min={p.minimum ?? p.exclusiveMinimum}
              max={p.maximum}
              value={cur === undefined || cur === null ? "" : String(cur)}
              onChange={(e) => set(key, e.target.value === "" ? undefined : Number(e.target.value))}
            />
          );
        } else {
          input = <input className="input" value={String(cur ?? "")} onChange={(e) => set(key, e.target.value)} />;
        }
        return (
          <label key={key} title={p.description} style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{label}</span>
            {input}
          </label>
        );
      })}
    </div>
  );
}
