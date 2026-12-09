import { useQuery } from "@tanstack/react-query";
import { v1, type GateFold, type GateGridPoint, type GateRunDetail } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, Panel } from "../../components/ui";
import { Empty, Loading } from "../../components/ui/States";
import { useTerminalStore } from "../../store/terminalStore";
import { fmtIstTime, istDate } from "../../utils/istTime";
import { EquityChart } from "../backtest/EquityChart";
import { fmtValue, gridSlices, libraryKeys, verdictTone, type GridSlice } from "./libraryTable";

const inr = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : `₹${v.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="u-mt-10px" aria-label={title}>
      <h3 className="panel-subhead mono amber fs-chrome">{title}</h3>
      {children}
    </section>
  );
}

function ChecksTable({ checks }: { checks: GateRunDetail["checks"] }) {
  const rows = Object.entries(checks ?? {});
  if (rows.length === 0) return <Empty>No checks recorded.</Empty>;
  return (
    <div className="table-wrap">
      <table className="term-table" data-testid="gate-checks">
        <thead><tr><th>CHECK</th><th>VALUE</th><th>THRESHOLD</th><th>RESULT</th><th>NOTE</th></tr></thead>
        <tbody>
          {rows.map(([k, c]) => (
            <tr key={k}>
              <td className="mono">{c.label ?? k}</td>
              <td className="mono">{fmtValue(c.value)}</td>
              <td className="mono muted">{c.threshold ?? "—"}</td>
              <td>
                <Badge tone={c.passed === true ? "pos" : c.passed === false ? "neg" : "muted"}>
                  {c.passed === true ? "PASS" : c.passed === false ? "FAIL" : "NOT TESTABLE"}
                </Badge>
              </td>
              <td className="mono muted fs-chrome">{c.note ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FoldsTable({ folds }: { folds: GateFold[] }) {
  return (
    <div className="table-wrap">
      <table className="term-table" data-testid="gate-folds">
        <thead><tr><th>FOLD</th><th>TRAIN</th><th>TEST</th><th>CHOSEN PARAMS</th><th>IS SHARPE</th><th>OOS SHARPE</th></tr></thead>
        <tbody>
          {folds.map((f) => (
            <tr key={f.index}>
              <td className="mono">{f.index}</td>
              <td className="mono muted">{String(f.train_start).slice(0, 10)} → {String(f.train_end).slice(0, 10)}</td>
              <td className="mono muted">{String(f.test_start).slice(0, 10)} → {String(f.test_end).slice(0, 10)}</td>
              <td className="mono">{JSON.stringify(f.params)}</td>
              <td className="mono">{fmtValue(f.is_sharpe)}</td>
              <td className={`mono ${f.oos_sharpe > 0 ? "pos" : "neg"}`}>{fmtValue(f.oos_sharpe)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function cellStyle(v: number | null, maxAbs: number): React.CSSProperties {
  if (v === null || !Number.isFinite(v) || maxAbs === 0) return {};
  const pct = Math.round((Math.abs(v) / maxAbs) * 55);
  return { background: `color-mix(in srgb, var(${v >= 0 ? "--pos" : "--neg"}) ${pct}%, transparent)` };
}

function HeatSlice({ s, maxAbs }: { s: GridSlice; maxAbs: number }) {
  return (
    <div className="table-wrap u-mt-6px">
      {s.title && <div className="mono muted fs-chrome">{s.title}</div>}
      <table className="term-table heatmap" aria-label={`Sharpe per grid point${s.title ? `, ${s.title}` : ""}`}>
        <thead>
          <tr>
            <th className="mono muted">{s.yKey ? `${s.yKey} ↓ / ${s.xKey} →` : `${s.xKey} →`}</th>
            {s.xs.map((x) => <th key={String(x)} className="mono">{String(x)}</th>)}
          </tr>
        </thead>
        <tbody>
          {s.cells.map((row, yi) => (
            <tr key={String(s.ys[yi])}>
              <th className="mono">{s.yKey ? String(s.ys[yi]) : "Sharpe"}</th>
              {row.map((v, xi) => {
                const sel = s.selected?.[0] === yi && s.selected?.[1] === xi;
                return (
                  <td key={xi} className={`mono${sel ? " heat-selected" : ""}`} style={cellStyle(v, maxAbs)} title={sel ? "selected parameters" : undefined}>
                    {v === null ? "·" : v.toFixed(2)}
                    {sel ? " ◆" : ""}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function GridHeatmap({ grid, selected }: { grid: GateGridPoint[]; selected: Record<string, unknown> | null | undefined }) {
  const slices = gridSlices(grid, selected);
  const maxAbs = Math.max(0, ...grid.map((g) => (Number.isFinite(g.sharpe) ? Math.abs(g.sharpe) : 0)));
  return (
    <div data-testid="gate-heatmap">
      <div className="mono muted fs-chrome">Full-window Sharpe per grid point; ◆ = selected. A plateau of similar colours is what the plateau check wants.</div>
      {slices.map((s) => <HeatSlice key={s.title || "grid"} s={s} maxAbs={maxAbs} />)}
    </div>
  );
}

function TradesTable({ trades, total }: { trades: NonNullable<GateRunDetail["trades"]>; total: number | null }) {
  if (trades.length === 0) return <Empty>The selected parameters made no trades.</Empty>;
  const cols = Object.keys(trades[0]);
  return (
    <>
      {total !== null && total > trades.length && <div className="mono muted fs-chrome">First {trades.length} of {total} trades.</div>}
      <div className="table-wrap u-maxh-320px u-ov-auto">
        <table className="term-table" data-testid="gate-trades">
          <thead><tr>{cols.map((c) => <th key={c}>{c.toUpperCase()}</th>)}</tr></thead>
          <tbody>
            {trades.map((t, i) => (
              <tr key={i}>{cols.map((c) => <td key={c} className="mono">{fmtValue(t[c])}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function CostsLine({ costs }: { costs: NonNullable<NonNullable<GateRunDetail["metrics"]>["costs"]> }) {
  return (
    <div className="row-wrap mono fs-chrome" data-testid="gate-costs">
      <span>TRADES {costs.trades}</span>
      <span>GROSS {inr(costs.gross_pnl)}</span>
      <span className="amber">COSTS {inr(costs.costs)}</span>
      <span className={costs.net_pnl >= 0 ? "pos" : "neg"}>NET {inr(costs.net_pnl)}</span>
    </div>
  );
}

function LedgerTable({ rows }: { rows: GateRunDetail["ledger"] }) {
  if (rows.length === 0) return <Empty>No ledger rows for this prereg.</Empty>;
  return (
    <div className="table-wrap u-maxh-260px u-ov-auto">
      <table className="term-table" data-testid="gate-ledger">
        <thead><tr><th>DATE</th><th>RUN</th><th>CONFIG</th><th>WHAT CHANGED</th><th>WINDOW</th><th>RESULT</th><th>DECISION</th></tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td className="mono">{r.date}</td><td className="mono">{r.run}</td><td className="mono muted">{r.config}</td>
              <td className="mono">{r.what_changed}</td><td className="mono muted">{r.window}</td>
              <td className="mono">{r.result}</td><td className="mono">{r.decision}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OpenInLab({ run }: { run: GateRunDetail }) {
  const setLabDraft = useTerminalStore((s) => s.setLabDraft);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const cfg = run.backtest_config;
  return (
    <button
      type="button"
      className="btn btn-xs"
      disabled={!cfg}
      title={cfg ? "Re-run the selected parameters as a normal backtest; it counts as a trial of this prereg" : run.backtest_config_error ?? ""}
      onClick={() => {
        if (!cfg) return;
        setLabDraft({ config: cfg as Record<string, unknown>, label: `gate run ${run.id}` });
        setWorkspace("F4_BACKTEST");
      }}
    >
      OPEN IN F4
    </button>
  );
}

function DetailBody({ run }: { run: GateRunDetail }) {
  const m = run.metrics ?? {};
  const equity = (m.oos_equity ?? []).map(([ts, equity]) => ({ ts, equity }));
  const imported = Boolean(m.imported_from);
  return (
    <>
      <div className="row-wrap mono fs-chrome">
        <Badge tone={verdictTone(run.verdict ?? "")}>{run.verdict ?? run.status.toUpperCase()}</Badge>
        <span>{run.strategy_id}{run.underlying ? ` · ${run.underlying}` : ""} · prereg {run.prereg}</span>
        <span className="muted">selected {JSON.stringify(m.selected ?? {})} · trials {m.trials ?? "—"}</span>
        {run.finished_at && <span className="muted">finished {istDate(Date.parse(run.finished_at))} {fmtIstTime(run.finished_at)} IST</span>}
        {imported && <Badge tone="muted" title={m.imported_from}>IMPORTED FROM REPORT</Badge>}
      </div>
      {m.warnings && m.warnings.length > 0 && (
        <Section title="WARNINGS">
          <ul className="mono amber fs-chrome" data-testid="gate-warnings">{m.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
        </Section>
      )}
      <Section title={m.holdout ? "§6.3 HOLD-OUT CHECKS" : "§6.2 CHECKS"}><ChecksTable checks={run.checks} /></Section>
      {!m.holdout && (
        <>
          <Section title="WALK-FORWARD FOLDS">
            {m.folds && m.folds.length > 0 ? <FoldsTable folds={m.folds} /> : <Empty>No fold rows recorded.</Empty>}
          </Section>
          <Section title="GRID">
            {m.grid && m.grid.length > 0 ? <GridHeatmap grid={m.grid} selected={m.selected} /> : <Empty>No grid rows recorded.</Empty>}
          </Section>
        </>
      )}
      <Section title={m.holdout ? `HOLD-OUT EQUITY (${m.window ?? ""})` : "OOS EQUITY (STITCHED WALK-FORWARD)"}>
        {equity.length >= 2 ? <EquityChart points={equity} /> : <Empty>{imported ? "Not in an imported report." : "No OOS equity recorded."}</Empty>}
      </Section>
      <Section title={m.holdout ? "COSTS — GROSS VS NET (HOLD-OUT WINDOW)" : "COSTS — GROSS VS NET (SELECTED PARAMETERS, FULL WINDOW)"}>
        {m.costs ? <CostsLine costs={m.costs} /> : <Empty>{imported ? "Not in an imported report." : "No cost totals recorded."}</Empty>}
      </Section>
      <Section title="TRADES (SELECTED PARAMETERS)">
        {run.trades ? <TradesTable trades={run.trades} total={run.trades_total} /> : <Empty>No trade list for this run.</Empty>}
      </Section>
      <Section title="PREREG">
        {run.prereg_markdown ? <pre className="mono fs-micro u-maxh-320px u-ov-auto" data-testid="gate-prereg">{run.prereg_markdown}</pre> : <Empty>Prereg file not found.</Empty>}
      </Section>
      <Section title="LEDGER ROWS OF THE PREREG"><LedgerTable rows={run.ledger ?? []} /></Section>
      {run.report_markdown && (
        <details className="u-mt-10px">
          <summary className="mono fs-chrome">REPORT ({run.report_path})</summary>
          <pre className="mono fs-micro u-maxh-420px u-ov-auto">{run.report_markdown}</pre>
        </details>
      )}
    </>
  );
}

/** M30.3: one gate run in full. Hold-out and paper actions (M30.4) arrive with M31.2/M31.3. */
export function LibraryDetail({ runId, onClose }: { runId: number; onClose: () => void }) {
  const q = useQuery({ queryKey: libraryKeys.run(runId), queryFn: () => v1.libraryRun(runId) });
  return (
    <Panel
      title={q.data?.metrics?.holdout ? `HOLD-OUT RUN ${runId}` : `GATE RUN ${runId}`}
      aria-label={`Gate run ${runId}`}
      right={
        <span className="row-wrap">
          {q.data && <OpenInLab run={q.data} />}
          <button type="button" className="btn btn-xs" onClick={onClose}>CLOSE</button>
        </span>
      }
    >
      {q.isPending && <Loading />}
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {q.data && <DetailBody run={q.data} />}
    </Panel>
  );
}
