import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1, type PreregCard } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, HCell, HGrid, Panel } from "../../components/ui";
import { DataTable } from "../../components/ui/DataTable";
import { GATE_WORD, OUTCOME_WORD, STEP_GLYPH, checkResultTone, checkTally, decisionTone, gateTone, outcomeTone } from "../../utils/researchPipeline";

type Doc = { kind: "report" | "prereg"; id: string };

function DocViewerBody({
  q,
}: {
  q: { isError: boolean; error: unknown; isPending: boolean; data?: { html: string }; refetch: () => Promise<unknown> };
}) {
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (q.isPending) return <div className="mono muted">Loading…</div>;
  if (!q.data) return null;
  return <div className="md-doc" dangerouslySetInnerHTML={{ __html: q.data.html }} />;
}

/** Server-rendered, server-escaped markdown (research/mdhtml.py): only a fixed tag set, no raw HTML, no scripts. */
function DocViewer({ doc, onClose }: { doc: Doc; onClose: () => void }) {
  const isReport = doc.kind === "report";
  const q = useQuery({
    queryKey: ["v1", "research-doc", doc.kind, doc.id],
    queryFn: () => (isReport ? v1.researchReport(doc.id) : v1.researchPreregDoc(doc.id)),
  });
  const title = isReport ? `REPORT — ${doc.id}` : `PREREG — ${doc.id}`;
  return (
    <Panel title={title} right={<button className="btn btn-xs" onClick={onClose}>CLOSE</button>}>
      <div data-testid="doc-viewer">
        <DocViewerBody q={q} />
      </div>
    </Panel>
  );
}

function Ledger({ prereg }: { prereg: string }) {
  const q = useQuery({ queryKey: ["v1", "research-ledger", prereg], queryFn: () => v1.researchLedger(prereg) });
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data) return <div className="mono muted">Loading ledger…</div>;
  const rows = q.data.rows.filter((r) => r.decision !== "trial").concat(q.data.rows.filter((r) => r.decision === "trial").slice(-3));
  return (
    <div className="stack-sm" data-testid={`ledger-${prereg}`}>
      <div className="mono muted fs-micro">
        {q.data.trials} distinct configurations counted · {Object.entries(q.data.by_decision).map(([k, v]) => `${v} ${k || "—"}`).join(" · ")}
        {q.data.by_decision.trial ? " (grid points shown: last 3)" : ""}
      </div>
      <DataTable
        wrapClassName="u-maxh-220px u-ov-auto"
        items={rows}
        headers={["DATE", "RUN", "WHAT CHANGED", "RESULT", "DECISION"]}
        renderRow={(r, i) => (
          <tr key={`${r.config_hash}-${i}`}>
            <td className="mono">{r.date}</td><td className="mono muted">{r.run}</td>
            <td className="mono fs-micro">{r.what_changed.slice(0, 110)}</td><td className="mono fs-micro">{r.result.slice(0, 90)}</td>
            <td><Badge tone={decisionTone(r.decision)}>{r.decision || "—"}</Badge></td>
          </tr>
        )}
      />
    </div>
  );
}

function CardSteps({ steps }: { steps: PreregCard["steps"] }) {
  return (
    <div className="u-d-flex u-gap-12px u-ws-wrap" aria-label="Pipeline stages">
      {steps.map((s) => {
        const g = STEP_GLYPH[s.state];
        return (
          <span key={s.key} className="mono fs-micro" title={s.detail} data-state={s.state}>
            <span className={g.tone}>{g.ch}</span> {s.label}
            {s.detail ? <span className="muted"> — {s.detail.slice(0, 80)}</span> : null}
          </span>
        );
      })}
    </div>
  );
}

function StrategyCheckRow({ k }: { k: PreregCard["checks"][number] }) {
  const resultLabel = k.result === "untestable" ? "N/A" : k.result.toUpperCase();
  return (
    <tr>
      <td className="mono muted">{k.n}</td><td className="mono fs-micro">{k.check}</td><td className="mono r">{k.value}</td><td className="mono r muted">{k.threshold}</td>
      <td><Badge tone={checkResultTone(k.result)}>{resultLabel}</Badge></td>
    </tr>
  );
}

function StrategyChecksVerdict({ verdict, tally }: { verdict: string | null | undefined; tally: ReturnType<typeof checkTally> }) {
  const untestableNote = tally.untestable ? <span className="muted"> · {tally.untestable} not testable yet</span> : null;
  return (
    <div className="mono fs-micro">
      <b>§6.2 verdict {verdict ?? ""}:</b> <span className="pos">{tally.pass} pass</span> · <span className="neg">{tally.fail} fail</span>
      {untestableNote}
    </div>
  );
}

function StrategyChecks({ c }: { c: PreregCard }) {
  const tally = checkTally(c.checks);
  if (c.kind !== "strategy" || c.checks.length === 0) return null;
  return (
    <div className="stack-sm" data-testid={`checks-${c.id}`}>
      <StrategyChecksVerdict verdict={c.verdict} tally={tally} />
      <DataTable
        items={c.checks}
        headers={["#", "CHECK", "VALUE", "BAR", "RESULT"]}
        renderRow={(k) => <StrategyCheckRow key={k.n} k={k} />}
      />
    </div>
  );
}

function SignalResultLine({ c }: { c: PreregCard }) {
  if (c.kind !== "signal" || !c.signal.result) return null;
  const cls = c.signal.decision === "pass" ? "pos" : "neg";
  return (
    <div className="mono fs-micro">
      <span className={cls}>{c.signal.decision?.toUpperCase()}</span> — {c.signal.result.replace(/;?\s*report .*$/, "")}
    </div>
  );
}

function CardActions({ c, open, onToggle, onDoc }: { c: PreregCard; open: boolean; onToggle: () => void; onDoc: (d: Doc) => void }) {
  const ledgerLabel = open ? "HIDE LEDGER" : `LEDGER (${c.trials} trials)`;
  return (
    <div className="u-d-flex u-gap-6px u-ws-wrap">
      <button className="btn btn-xs" onClick={() => onDoc({ kind: "prereg", id: c.id })}>PREREG</button>
      {c.reports.map((r) => (
        <button key={r} className="btn btn-xs" onClick={() => onDoc({ kind: "report", id: r })} title={r}>
          REPORT {r.replace(`${c.id}-`, "").replace(/\.md$/, "").slice(0, 28)}
        </button>
      ))}
      <button className="btn btn-xs" aria-expanded={open} onClick={onToggle}>{ledgerLabel}</button>
    </div>
  );
}

function Card({ c, onDoc }: { c: PreregCard; onDoc: (d: Doc) => void }) {
  const [open, setOpen] = useState(false);
  const strategiesLabel = c.strategy_ids.length ? ` · ${c.strategy_ids.join(", ")}` : "";
  return (
    <div className="panel" data-testid={`prereg-${c.id}`} data-outcome={c.outcome}>
      <div className="panel-head">
        <span><span className="amber">{c.id}</span> <span className="muted">· {c.kind}{strategiesLabel}</span></span>
        <Badge tone={outcomeTone(c.outcome)}>{OUTCOME_WORD[c.outcome]}</Badge>
      </div>
      <div className="panel-body stack-sm">
        <div className="mono fs-chrome">{c.title}</div>
        <CardSteps steps={c.steps} />
        <StrategyChecks c={c} />
        <SignalResultLine c={c} />
        {c.overview.status && <div className="mono muted fs-micro">README: {c.overview.status}</div>}
        <CardActions c={c} open={open} onToggle={() => setOpen(!open)} onDoc={onDoc} />
        {open && <Ledger prereg={c.id} />}
      </div>
    </div>
  );
}

type PipelineData = NonNullable<Awaited<ReturnType<typeof v1.researchPreregs>>>;

function HoldoutPanel({ holdout }: { holdout: PipelineData["holdout"] }) {
  return (
    <Panel title="HOLD-OUT">
      <div className="stack-sm" data-testid="holdout-banner">
        <div className="mono fs-chrome">Locked from <b>{holdout.default_start ?? "—"}</b>: no research run may read it (the dashboard refuses). One final run per prereg, after §6.2 passes.</div>
        {holdout.strategies.map((s) => {
          const reads = s.ui_reads > 0 ? ` · ${s.ui_reads} dashboard read${s.ui_reads === 1 ? "" : "s"} logged` : "";
          return (
            <div key={s.strategy_id} className="mono fs-micro" data-testid={`holdout-${s.strategy_id}`}>
              {s.strategy_id} → {s.prereg} · from {s.holdout_start} · <span className={gateTone(s.status)}>{GATE_WORD[s.status]}</span>{reads}
            </div>
          );
        })}
      </div>
    </Panel>
  );
}

function RegisterPanel({ register, onDoc }: { register: PipelineData["register"]; onDoc: (d: Doc) => void }) {
  return (
    <Panel title="ACCEPTED SIGNALS (REGISTER)">
      {register.length === 0 ? <div className="mono muted">No signal accepted yet.</div> : (
        <table className="term-table" data-testid="register">
          <thead><tr><th>SIGNAL</th><th>V</th><th>HORIZON</th><th>KIND</th><th>ACCEPTED</th><th>EVIDENCE</th></tr></thead>
          <tbody>{register.map((r) => (
            <tr key={`${r.id}-${r.version}`} title={r.rationale}>
              <td className="mono cyan">{r.id}</td><td className="mono r">{r.version}</td><td className="mono r">{r.horizon}d</td><td className="mono">{r.kind}</td><td className="mono">{r.accepted}</td>
              <td><button className="btn btn-xs" onClick={() => onDoc({ kind: "report", id: r.evidence.split("/").pop() ?? r.evidence })}>REPORT</button></td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </Panel>
  );
}

/** MIS-2: the research pipeline, read-only (approvals stay commits). Cards from prereg files + ledger + register. */
export function PipelinePanel() {
  const q = useQuery({ queryKey: ["v1", "research-pipeline"], queryFn: v1.researchPreregs, staleTime: 30_000 });
  const [doc, setDoc] = useState<Doc | null>(null);
  const d = q.data;
  return (
    <div className="stack" data-testid="pipeline">
      <div className="hg-title mono"><span className="amber">RESEARCH PIPELINE</span><span className="muted">preregs → signal test → register → strategy gate → hold-out · read-only, from docs/research</span></div>
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {d && (
        <HGrid>
          <HCell span={12}><HoldoutPanel holdout={d.holdout} /></HCell>
          {d.preregs.map((c) => <HCell key={c.id} span={6}><Card c={c} onDoc={setDoc} /></HCell>)}
          <HCell span={12}><RegisterPanel register={d.register} onDoc={setDoc} /></HCell>
          {doc && <HCell span={12}><DocViewer doc={doc} onClose={() => setDoc(null)} /></HCell>}
        </HGrid>
      )}
    </div>
  );
}
