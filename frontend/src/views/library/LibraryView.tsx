import { depKeys } from "../../hooks/depKeys";
import { createContext, useContext, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type LibraryLine, type LibraryRow } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, HCell, HGrid, Panel } from "../../components/ui";
import { Empty, Loading } from "../../components/ui/States";
import { useTerminalStore } from "../../store/terminalStore";
import { BatchProgress } from "./BatchProgress";
import { LibraryDetail } from "./LibraryDetail";
import {
  CHECK_COLUMNS,
  columnCell,
  coverageText,
  fmtSeconds,
  holdoutAction,
  libraryKeys,
  paperAction,
  selectable,
  sortRows,
  stateBadge,
  verdictText,
  verdictTone,
} from "./libraryTable";


const passTone = (p: boolean | null) => (p === true ? "pos" : p === false ? "neg" : "muted");

/** Row actions: hold-out from the table without threading props through every row component. */
const HoldoutCtx = createContext<{ sid: string; ask: (sid: string, l: LibraryLine) => void }>({ sid: "", ask: () => {} });

function HoldoutCell({ l, onOpen }: { l: LibraryLine; onOpen: (runId: number) => void }) {
  const { sid, ask } = useContext(HoldoutCtx);
  const a = holdoutAction(l);
  if (a.kind === "open") {
    return (
      <td>
        <button type="button" className="btn btn-xs" onClick={() => onOpen(l.holdout!.run_id)} aria-label={`Open hold-out run ${l.holdout!.run_id} (${l.label})`}>
          <Badge tone={verdictTone(a.text)} title={a.why}>{a.text}</Badge>
        </button>
      </td>
    );
  }
  if (a.kind === "run") {
    return (
      <td>
        <button type="button" className="btn btn-xs btn-amber" onClick={() => ask(sid, l)} aria-label={`Run the hold-out of ${sid} ${l.label}`}>
          {a.text}
        </button>
      </td>
    );
  }
  return <td className="mono muted" title={a.why}>—</td>;
}

/** M31.3: create the line's paper deployment (state created, not started) and open F1 to check and start it. */
function PaperCell({ l }: { l: LibraryLine }) {
  const { sid } = useContext(HoldoutCtx);
  const qc = useQueryClient();
  const showToast = useTerminalStore((s) => s.showToast);
  const key = useRef("");
  if (!key.current) key.current = crypto.randomUUID();
  const a = paperAction(l);
  const toFleet = () => useTerminalStore.getState().setWorkspace("F1_FLEET");
  const create = useMutation({
    mutationFn: () => v1.createGatedPaper(sid, l.key, key.current),
    onSuccess: (d) => {
      showToast(`Paper deployment ${d.deployment_id} created: check the preflight and START it in F1`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "library"] });
      void qc.invalidateQueries({ queryKey: depKeys.list });
      toFleet();
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  if (a.kind === "open") {
    return (
      <td>
        <button type="button" className="btn btn-xs" onClick={toFleet} title={a.why} aria-label={`Open paper deployment ${a.text} in F1`}>
          {a.text}
        </button>
      </td>
    );
  }
  if (a.kind === "create") {
    return (
      <td>
        <button type="button" className="btn btn-xs btn-amber" disabled={create.isPending} onClick={() => create.mutate()}
          aria-label={`Create the paper deployment of ${sid} ${l.label}`}>
          {create.isPending ? "CREATING…" : a.text}
        </button>
      </td>
    );
  }
  return <td className="mono muted" title={a.why}>—</td>;
}

function LineCells({ l, onOpen }: { l: LibraryLine; onOpen: (runId: number) => void }) {
  const verdict = verdictText(l);
  return (
    <>
      <td className="mono" title={l.coverage.note || l.coverage.report || ""}>{coverageText(l.coverage)}</td>
      <td>
        {l.run ? (
          <button type="button" className="btn btn-xs" onClick={() => onOpen(l.run!.run_id)} aria-label={`Open gate run ${l.run.run_id} (${l.label})`}>
            <Badge tone={verdictTone(verdict)}>{verdict}</Badge>
          </button>
        ) : (
          <Badge tone="muted">{verdict}</Badge>
        )}
      </td>
      <HoldoutCell l={l} onOpen={onOpen} />
      <PaperCell l={l} />
      {CHECK_COLUMNS.map((c) => {
        const cell = columnCell(l, c.key);
        return (
          <td key={c.label} className={`mono ${passTone(cell.passed)}`} title={cell.title}>
            {cell.text}
          </td>
        );
      })}
      <td className="mono">{l.run?.trials ?? "—"}</td>
    </>
  );
}

function StrategyRows({
  r,
  checked,
  onToggle,
  onOpen,
}: {
  r: LibraryRow;
  checked: boolean;
  onToggle: (on: boolean) => void;
  onOpen: (runId: number) => void;
}) {
  const { ask } = useContext(HoldoutCtx);
  const sel = selectable(r);
  const badge = stateBadge(r);
  const single = r.lines.length === 1 && r.lines[0].key === "";
  const blank = CHECK_COLUMNS.length + 5;
  return (
    <HoldoutCtx.Provider value={{ sid: r.strategy_id, ask }}>
      <tr className="library-strategy-row">
        <td>
          <input
            type="checkbox"
            checked={checked}
            disabled={!sel.ok}
            title={sel.why}
            aria-label={`Select ${r.strategy_id} for a gate batch${sel.ok ? "" : ` (${sel.why})`}`}
            onChange={(e) => onToggle(e.target.checked)}
          />
        </td>
        <td className="mono cyan" title={r.summary}>
          {r.strategy_id}
          {single ? <span className="muted"> · {r.lines[0].label}</span> : null}
        </td>
        <td className="mono">{r.prereg?.sleeve ?? "—"}</td>
        <td className="mono">{r.instrument ?? "—"}</td>
        <td>
          <Badge tone={badge.tone} title={r.prereg?.error ?? r.stage}>{badge.text}</Badge>
        </td>
        <td className="mono" title="trials of this prereg (ledger)">{r.prereg ? r.trials : "—"}</td>
        {single ? <LineCells l={r.lines[0]} onOpen={onOpen} /> : <td colSpan={blank} />}
      </tr>
      {!single &&
        r.lines.map((l) => (
          <tr key={l.key} className="library-line-row">
            <td />
            <td className="mono muted">↳ {l.label}</td>
            <td colSpan={4} />
            <LineCells l={l} onOpen={onOpen} />
          </tr>
        ))}
    </HoldoutCtx.Provider>
  );
}

function LibraryTable({
  rows,
  picked,
  setPicked,
  onOpen,
}: {
  rows: LibraryRow[];
  picked: string[];
  setPicked: (ids: string[]) => void;
  onOpen: (runId: number) => void;
}) {
  if (rows.length === 0) return <Empty>No strategy plugins registered — see docs/guides/strategy-plugins.md.</Empty>;
  return (
    <div className="table-wrap">
      <table className="term-table" data-testid="library-table">
        <thead>
          <tr>
            <th aria-label="select" />
            <th>STRATEGY</th>
            <th>SLEEVE</th>
            <th>INSTRUMENT</th>
            <th>STATE</th>
            <th title="trials of the prereg">TRIALS</th>
            <th title="lowest grid-point option-leg coverage, or symbols with bars">COVERAGE</th>
            <th>VERDICT</th>
            <th title="§6.3: the one run over the locked last 12 months, after a §6.2 pass">HOLD-OUT</th>
            <th title="M31.3: paper deployment of the gated config, after the hold-out passed">PAPER</th>
            {CHECK_COLUMNS.map((c) => <th key={c.label}>{c.label}</th>)}
            <th title="trials counted by the gate run">RUN TRIALS</th>
          </tr>
        </thead>
        <tbody>
          {sortRows(rows).map((r) => (
            <StrategyRows
              key={r.strategy_id}
              r={r}
              checked={picked.includes(r.strategy_id)}
              onToggle={(on) => setPicked(on ? [...picked, r.strategy_id] : picked.filter((x) => x !== r.strategy_id))}
              onOpen={onOpen}
            />
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** LIB-08 before LIB-03: what the batch will run, how long it may take and which runs data gaps would refuse. */
function RunConfirm({ ids, onCancel, onStarted }: { ids: string[]; onCancel: () => void; onStarted: (batchId: number) => void }) {
  const qc = useQueryClient();
  const showToast = useTerminalStore((s) => s.showToast);
  const key = useRef(""); // one key per confirmation: a double click replays, never starts two
  if (!key.current) key.current = crypto.randomUUID();
  const est = useQuery({ queryKey: libraryKeys.estimate(ids), queryFn: () => v1.libraryEstimate(ids) });
  const start = useMutation({
    mutationFn: () => v1.startLibraryBatch(ids, key.current),
    onSuccess: (b) => {
      showToast(`Gate batch ${b.batch_id} queued (${b.runs.length} runs)`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "library"] });
      onStarted(b.batch_id);
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const items = est.data?.items ?? [];
  const known = items.every((x) => x.est_seconds !== null);
  const total = items.reduce((a, x) => a + (x.est_seconds ?? 0), 0);
  return (
    <Panel title={`RUN SELECTED — ${ids.length} STRATEG${ids.length === 1 ? "Y" : "IES"}`} tone="warn" aria-label="Confirm gate batch">
      {est.isPending && <Loading label="ESTIMATING…" />}
      {est.isError && <ErrorCard err={est.error} onRetry={() => void est.refetch()} />}
      {est.data && (
        <>
          <div className="table-wrap">
            <table className="term-table">
              <thead>
                <tr><th>STRATEGY</th><th>UNDERLYING</th><th>GRID</th><th>ENGINE RUNS</th><th>EST. TIME</th><th>DATA</th></tr>
              </thead>
              <tbody>
                {items.map((x) => (
                  <tr key={`${x.strategy_id}:${x.underlying}`}>
                    <td className="mono cyan">{x.strategy_id}</td>
                    <td className="mono">{x.underlying || "—"}</td>
                    <td className="mono">{x.grid_points}</td>
                    <td className="mono">{x.engine_runs}</td>
                    <td className="mono">{fmtSeconds(x.est_seconds)}</td>
                    <td className={`mono ${x.data_gap ? "neg" : "pos"}`}>{x.data_gap ? `missing: ${x.data_gap} (will be refused)` : "ok"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mono muted fs-chrome">
            Total {known ? fmtSeconds(Math.round(total)) : "partly unknown"}. Each run spends the prereg's one gate: a re-run needs a new prereg.
          </p>
        </>
      )}
      <div className="row-wrap">
        <button type="button" className="btn btn-amber" disabled={!est.data || start.isPending} onClick={() => start.mutate()}>
          {start.isPending ? "QUEUEING…" : "START BATCH"}
        </button>
        <button type="button" className="btn" onClick={onCancel}>CANCEL</button>
      </div>
    </Panel>
  );
}

/** M31.2: the one hold-out run is spent for good, so it is confirmed here first. */
function HoldoutConfirm({ sid, l, onCancel, onStarted }: { sid: string; l: LibraryLine; onCancel: () => void; onStarted: (batchId: number) => void }) {
  const qc = useQueryClient();
  const showToast = useTerminalStore((s) => s.showToast);
  const key = useRef("");
  if (!key.current) key.current = crypto.randomUUID();
  const start = useMutation({
    mutationFn: () => v1.startHoldout(sid, l.key, key.current),
    onSuccess: (b) => {
      showToast(`Hold-out run of ${sid}${l.key ? ` ${l.key}` : ""} queued`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "library"] });
      onStarted(b.batch_id);
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return (
    <Panel title={`RUN HOLD-OUT — ${sid} · ${l.label}`} tone="warn" aria-label="Confirm hold-out run">
      <p className="mono fs-chrome">
        The gate&apos;s selected parameters {l.run?.selected ? <code>{JSON.stringify(l.run.selected)}</code> : null} run once over the
        locked hold-out window (bars before it only warm the strategy up). Pass = Sharpe &gt; 0 and drawdown within the §6.2 limit.
      </p>
      <p className="mono amber fs-chrome">This can never be repeated: a fail closes this prereg for {l.label}. Data must reach the present, or the run is refused before it starts.</p>
      <div className="row-wrap">
        <button type="button" className="btn btn-amber" disabled={start.isPending} onClick={() => start.mutate()}>
          {start.isPending ? "QUEUEING…" : "RUN THE HOLD-OUT ONCE"}
        </button>
        <button type="button" className="btn" onClick={onCancel}>CANCEL</button>
      </div>
    </Panel>
  );
}

function useActiveBatch(chosen: number | null) {
  const batches = useQuery({ queryKey: libraryKeys.batches, queryFn: () => v1.libraryBatches(10), refetchInterval: 15_000 });
  const live = batches.data?.items.find((b) => ["queued", "running", "cancelling"].includes(b.status));
  return { batches, batchId: chosen ?? live?.batch_id ?? batches.data?.items[0]?.batch_id ?? null };
}

/** F13 LIBRARY (M30): every strategy plugin with its prereg, data coverage and §6.2 verdict per underlying. */
export function LibraryView() {
  const q = useQuery({ queryKey: libraryKeys.catalog, queryFn: v1.library, refetchInterval: 30_000 });
  const [picked, setPicked] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const [batchChoice, setBatchChoice] = useState<number | null>(null);
  const [runId, setRunId] = useState<number | null>(null);
  const [holdout, setHoldout] = useState<{ sid: string; l: LibraryLine } | null>(null);
  const { batches, batchId } = useActiveBatch(batchChoice);
  const rows = useMemo(() => q.data?.items ?? [], [q.data]);
  const pickable = picked.filter((id) => rows.some((r) => r.strategy_id === id && selectable(r).ok));
  return (
    <HGrid>
      <HCell span={12}>
        <Panel
          title="LIBRARY — STRATEGIES, PREREGS & §6.2 GATES"
          right={
            <span className="row-wrap">
              <span className="mono muted fs-chrome" title="trials across the library, each prereg counted once">
                TRIALS (LIBRARY) {q.data?.trials_total ?? "—"}
              </span>
              <button type="button" className="btn btn-xs btn-amber" disabled={pickable.length === 0} onClick={() => setConfirming(true)}>
                RUN SELECTED ({pickable.length})
              </button>
            </span>
          }
        >
          {q.isPending && <Loading />}
          {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
          {q.data && (
            <HoldoutCtx.Provider value={{ sid: "", ask: (sid, l) => setHoldout({ sid, l }) }}>
              <LibraryTable rows={rows} picked={pickable} setPicked={setPicked} onOpen={setRunId} />
            </HoldoutCtx.Provider>
          )}
        </Panel>
      </HCell>
      {holdout && (
        <HCell span={12}>
          <HoldoutConfirm
            sid={holdout.sid}
            l={holdout.l}
            onCancel={() => setHoldout(null)}
            onStarted={(id) => {
              setHoldout(null);
              setBatchChoice(id);
            }}
          />
        </HCell>
      )}
      {confirming && (
        <HCell span={12}>
          <RunConfirm
            ids={pickable}
            onCancel={() => setConfirming(false)}
            onStarted={(id) => {
              setConfirming(false);
              setPicked([]);
              setBatchChoice(id);
            }}
          />
        </HCell>
      )}
      <HCell span={12}>
        {batches.isError ? (
          <ErrorCard err={batches.error} onRetry={() => void batches.refetch()} />
        ) : batchId !== null ? (
          <BatchProgress
            batchId={batchId}
            batches={batches.data?.items ?? []}
            onChoose={setBatchChoice}
            onOpenRun={setRunId}
          />
        ) : (
          <Panel title="GATE BATCHES"><Empty>No gate batch yet — select approved strategies and RUN SELECTED.</Empty></Panel>
        )}
      </HCell>
      {runId !== null && (
        <HCell span={12}>
          <LibraryDetail runId={runId} onClose={() => setRunId(null)} />
        </HCell>
      )}
    </HGrid>
  );
}
