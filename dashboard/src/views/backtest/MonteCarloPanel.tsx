import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { v1, type MonteCarloResult } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";

const pct = (x: number | undefined) => (x === undefined ? "—" : `${(x * 100).toFixed(2)}%`);
const PCTS = ["p5", "p25", "p50", "p75", "p95"] as const;

/** Resamples a finished run's trades/daily returns: how bad could the path have been with the same edge? */
export function MonteCarloPanel({ runId }: { runId: string }) {
  const [method, setMethod] = useState("bootstrap");
  const [source, setSource] = useState("trades");
  const [sims, setSims] = useState("1000");
  const m = useMutation({
    mutationFn: () => v1.monteCarlo(runId, { method, source, n_sims: Number(sims) }),
  });
  const out: MonteCarloResult | undefined = m.data;
  const col = { display: "flex", flexDirection: "column", gap: 3 } as const;
  const lbl = (t: string) => <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{t}</span>;
  const simsOk = Number(sims) >= 1 && Number(sims) <= 100000;
  return (
    <div data-testid="monte-carlo">
      <div className="muted mono" style={{ fontSize: "var(--fs-micro)", marginBottom: 4 }}>MONTE CARLO</div>
      <div style={{ display: "flex", gap: 10, alignItems: "flex-end", flexWrap: "wrap" }}>
        <label style={col}>{lbl("METHOD")}
          <select className="select" value={method} onChange={(e) => setMethod(e.target.value)}>
            <option value="bootstrap">Bootstrap (resample with replacement)</option>
            <option value="shuffle">Shuffle (re-order same returns)</option>
            <option value="block">Block bootstrap (keeps streaks)</option>
          </select>
        </label>
        <label style={col}>{lbl("RETURNS")}
          <select className="select" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="trades">Per trade</option>
            <option value="daily">Daily</option>
          </select>
        </label>
        <label style={col}>{lbl("SIMULATIONS")}
          <input className="input" inputMode="numeric" value={sims} onChange={(e) => setSims(e.target.value)} />
        </label>
        <button className="btn btn-amber" disabled={!simsOk || m.isPending} onClick={() => m.mutate()}>
          {m.isPending ? "SIMULATING…" : "RUN MONTE CARLO"}
        </button>
      </div>
      {out && (
        <table className="term-table" style={{ marginTop: 8 }}>
          <thead><tr><th />{PCTS.map((p) => <th key={p}>{p.toUpperCase()}</th>)}</tr></thead>
          <tbody>
            <tr><td className="mono">FINAL RETURN</td>{PCTS.map((p) => <td key={p} className="mono r">{pct(out.final_return[p])}</td>)}</tr>
            <tr><td className="mono">MAX DRAWDOWN</td>{PCTS.map((p) => <td key={p} className="mono r">{pct(out.max_drawdown[p])}</td>)}</tr>
            <tr>
              <td className="mono" colSpan={6}>
                P(loss) {pct(out.prob_loss)} · P(drawdown &gt; {pct(out.dd_threshold)}) {pct(out.prob_drawdown_exceeds)} ·
                {" "}{out.n_sims} sims of {out.n_obs} {out.source === "trades" ? "trades" : "days"} ({out.method})
              </td>
            </tr>
          </tbody>
        </table>
      )}
      {m.isError && <ErrorCard err={m.error} onRetry={() => m.mutate()} />}
    </div>
  );
}
