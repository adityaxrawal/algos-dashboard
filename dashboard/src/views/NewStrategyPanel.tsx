import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { formatError } from "../api/client";
import { v1 } from "../api/v1";
import { useTerminalStore } from "../store/terminalStore";

const col = { display: "flex", flexDirection: "column", gap: 3 } as const;
const lbl = (t: string) => <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{t}</span>;
const ID = /^[a-z][a-z0-9]*(-[a-z0-9]+)*$/;

/** Preview the files `algod new-strategy` would write. Code is only ever written by the CLI, never by the web app. */
export function NewStrategyPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const [name, setName] = useState("");
  const [kind, setKind] = useState("mean-reversion");
  const m = useMutation({ mutationFn: () => v1.scaffoldPreview(name.trim(), kind), onError: (e) => showToast(formatError(e), "err") });
  const valid = name.trim().length >= 3 && name.trim().length <= 40 && ID.test(name.trim());
  return (
    <div className="panel" data-testid="new-strategy">
      <div className="panel-head"><span>NEW STRATEGY</span></div>
      <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
          A strategy is a Python plugin. This previews what the generator writes (params model with the form schema, a HYPOTHESIS block to fill in, a golden-fixture
          test that skips until you verify it by hand). Run the command in your terminal — the web app never writes code to disk. You can also write a plugin by hand
          from docs/guides/strategy-plugins.md.
        </div>
        <div className="config-form-grid">
          <label style={col}>{lbl("STRATEGY ID (lowercase, hyphens)")}<input className="input" data-testid="ns-name" placeholder="vwap-fade" value={name} onChange={(e) => setName(e.target.value)} /></label>
          <label style={col}>{lbl("TEMPLATE")}
            <select className="select" data-testid="ns-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="mean-reversion">Mean reversion (z-score, long-only)</option>
              <option value="momentum">Momentum (channel breakout, long-only)</option>
              <option value="blank">Blank</option>
            </select>
          </label>
        </div>
        <div><button className="btn btn-amber" data-testid="ns-preview" disabled={!valid || m.isPending} onClick={() => m.mutate()}>PREVIEW</button>
          {!valid && name.trim() !== "" && <span className="mono muted" style={{ marginLeft: 8, fontSize: "var(--fs-micro)" }}>3–40 chars, lowercase letters/digits/single hyphens</span>}</div>
        {m.data && (
          <div data-testid="ns-result">
            <div className="mono" style={{ margin: "6px 0" }}>Run: <b data-testid="ns-command">{m.data.command}</b></div>
            {m.data.files.map((f) => (
              <details key={f.path} style={{ marginBottom: 4 }}>
                <summary className="mono">{f.path}</summary>
                <pre className="mono" style={{ fontSize: "var(--fs-micro)", overflow: "auto", maxHeight: 280 }}>{f.content}</pre>
              </details>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
