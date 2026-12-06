import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { v1, type MonteCarloResult } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";

const pct = (x: number | undefined) => (x === undefined ? "—" : `${(x * 100).toFixed(2)}%`);
const PCTS = ["p5", "p25", "p50", "p75", "p95"] as const;

function MonteCarloTable({ out }: { out: MonteCarloResult }) {
  const unit = out.source === "trades" ? "trades" : "days";
  return (
    <table className="term-table u-mt-8px">
      <thead><tr><th />{PCTS.map((p) => <th key={p}>{p.toUpperCase()}</th>)}</tr></thead>
      <tbody>
        <tr><td className="mono">FINAL RETURN</td>{PCTS.map((p) => <td key={p} className="mono r">{pct(out.final_return[p])}</td>)}</tr>
        <tr><td className="mono">MAX DRAWDOWN</td>{PCTS.map((p) => <td key={p} className="mono r">{pct(out.max_drawdown[p])}</td>)}</tr>
        <tr>
          <td className="mono" colSpan={6}>
            P(loss) {pct(out.prob_loss)} · P(drawdown &gt; {pct(out.dd_threshold)}) {pct(out.prob_drawdown_exceeds)} ·
            {" "}{out.n_sims} sims of {out.n_obs} {unit} ({out.method})
          </td>
        </tr>
      </tbody>
    </table>
  );
}

const isValidSims = (raw: string) => {
  const n = Number(raw);
  return n >= 1 && n <= 100000;
};

function MonteCarloOutput({
  data,
  isError,
  error,
  onRetry,
}: {
  data: MonteCarloResult | undefined;
  isError: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  if (isError) return <ErrorCard err={error} onRetry={onRetry} />;
  if (data) return <MonteCarloTable out={data} />;
  return null;
}

/** Resamples a finished run's trades/daily returns: how bad could the path have been with the same edge? */
export function MonteCarloPanel({ runId }: { runId: string }) {
  const [method, setMethod] = useState("bootstrap");
  const [source, setSource] = useState("trades");
  const [sims, setSims] = useState("1000");
  const m = useMutation({
    mutationFn: () => v1.monteCarlo(runId, { method, source, n_sims: Number(sims) }),
  });
  const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;
  const disabled = !isValidSims(sims) || m.isPending;
  return (
    <div data-testid="monte-carlo">
      <div className="muted mono u-fs-micro u-mb-4px">MONTE CARLO</div>
      <div className="u-d-flex u-gap-10px u-ai-flex-end u-fw-wrap">
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("METHOD")}
          <select className="select" value={method} onChange={(e) => setMethod(e.target.value)}>
            <option value="bootstrap">Bootstrap (resample with replacement)</option>
            <option value="shuffle">Shuffle (re-order same returns)</option>
            <option value="block">Block bootstrap (keeps streaks)</option>
          </select>
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("RETURNS")}
          <select className="select" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="trades">Per trade</option>
            <option value="daily">Daily</option>
          </select>
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SIMULATIONS")}
          <input className="input" inputMode="numeric" value={sims} onChange={(e) => setSims(e.target.value)} />
        </label>
        <button className="btn btn-amber" disabled={disabled} onClick={() => m.mutate()}>
          {m.isPending ? "SIMULATING…" : "RUN MONTE CARLO"}
        </button>
      </div>
      <MonteCarloOutput data={m.data} isError={m.isError} error={m.error} onRetry={() => m.mutate()} />
    </div>
  );
}
