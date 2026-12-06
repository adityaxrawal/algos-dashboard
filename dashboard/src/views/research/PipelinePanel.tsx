import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1, type PreregCard } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, HCell, HGrid, Panel } from "../../components/ui";
import { GATE_WORD, OUTCOME_WORD, STEP_GLYPH, checkResultTone, checkTally, decisionTone, gateTone, outcomeTone } from "../../utils/researchPipeline";

type Doc = { kind: "report" | "prereg"; id: string };

/** Server-rendered, server-escaped markdown (research/mdhtml.py): only a fixed tag set, no raw HTML, no scripts. */
function DocViewer({ doc, onClose }: { doc: Doc; onClose: () => void }) {
  const q = useQuery({
    queryKey: ["v1", "research-doc", doc.kind, doc.id],
    queryFn: () => (doc.kind === "report" ? v1.researchReport(doc.id) : v1.researchPreregDoc(doc.id)),
  });
  return (
    <Panel title={doc.kind === "report" ? `REPORT — ${doc.id}` : `PREREG — ${doc.id}`} right={<button className="btn btn-xs" onClick={onClose}>CLOSE</button>}>
      <div data-testid="doc-viewer">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {!q.data && !q.isError && <div className="mono muted">Loading…</div>}
        {q.data && <div className="md-doc" dangerouslySetInnerHTML={{ __html: q.data.html }} />}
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
      <div className="u-maxh-220px u-ov-auto">
        <table className="term-table">
          <thead><tr><th>DATE</th><th>RUN</th><th>WHAT CHANGED</th><th>RESULT</th><th>DECISION</th></tr></thead>
          <tbody>{rows.map((r, i) => (
            <tr key={`${r.config_hash}-${i}`}>
              <td className="mono">{r.date}</td><td className="mono muted">{r.run}</td>
              <td className="mono fs-micro">{r.what_changed.slice(0, 110)}</td><td className="mono fs-micro">{r.result.slice(0, 90)}</td>
              <td><Badge tone={decisionTone(r.decision)}>{r.decision || "—"}</Badge></td>
            </tr>
          ))}</tbody>
        </table>
      </div>
    </div>
  );
}

function Card({ c, onDoc }: { c: PreregCard; onDoc: (d: Doc) => void }) {
  const [open, setOpen] = useState(false);
  const tally = checkTally(c.checks);
  return (
    <div className="panel" data-testid={`prereg-${c.id}`} data-outcome={c.outcome}>
      <div className="panel-head">
        <span><span className="amber">{c.id}</span> <span className="muted">· {c.kind}{c.strategy_ids.length ? ` · ${c.strategy_ids.join(", ")}` : ""}</span></span>
        <Badge tone={outcomeTone(c.outcome)}>{OUTCOME_WORD[c.outcome]}</Badge>
      </div>
      <div className="panel-body stack-sm">
        <div className="mono fs-chrome">{c.title}</div>
        <div className="u-d-flex u-gap-12px u-ws-wrap" aria-label="Pipeline stages">
          {c.steps.map((s) => {
            const g = STEP_GLYPH[s.state];
            return (
              <span key={s.key} className="mono fs-micro" title={s.detail} data-state={s.state}>
                <span className={g.tone}>{g.ch}</span> {s.label}{s.detail ? <span className="muted"> — {s.detail.slice(0, 80)}</span> : null}
              </span>
            );
          })}
        </div>
        {c.kind === "strategy" && c.checks.length > 0 && (
          <div className="stack-sm" data-testid={`checks-${c.id}`}>
            <div className="mono fs-micro"><b>§6.2 verdict {c.verdict ?? ""}:</b> <span className="pos">{tally.pass} pass</span> · <span className="neg">{tally.fail} fail</span>{tally.untestable ? <span className="muted"> · {tally.untestable} not testable yet</span> : null}</div>
            <table className="term-table">
              <thead><tr><th>#</th><th>CHECK</th><th>VALUE</th><th>BAR</th><th>RESULT</th></tr></thead>
              <tbody>{c.checks.map((k) => (
                <tr key={k.n}><td className="mono muted">{k.n}</td><td className="mono fs-micro">{k.check}</td><td className="mono r">{k.value}</td><td className="mono r muted">{k.threshold}</td>
                  <td><Badge tone={checkResultTone(k.result)}>{k.result === "untestable" ? "N/A" : k.result.toUpperCase()}</Badge></td></tr>
              ))}</tbody>
            </table>
          </div>
        )}
        {c.kind === "signal" && c.signal.result && <div className="mono fs-micro"><span className={c.signal.decision === "pass" ? "pos" : "neg"}>{c.signal.decision?.toUpperCase()}</span> — {c.signal.result.replace(/;?\s*report .*$/, "")}</div>}
        {c.overview.status && <div className="mono muted fs-micro">README: {c.overview.status}</div>}
        <div className="u-d-flex u-gap-6px u-ws-wrap">
          <button className="btn btn-xs" onClick={() => onDoc({ kind: "prereg", id: c.id })}>PREREG</button>
          {c.reports.map((r) => <button key={r} className="btn btn-xs" onClick={() => onDoc({ kind: "report", id: r })} title={r}>REPORT {r.replace(`${c.id}-`, "").replace(/\.md$/, "").slice(0, 28)}</button>)}
          <button className="btn btn-xs" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "HIDE LEDGER" : `LEDGER (${c.trials} trials)`}</button>
        </div>
        {open && <Ledger prereg={c.id} />}
      </div>
    </div>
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
          <HCell span={12}>
            <Panel title="HOLD-OUT">
              <div className="stack-sm" data-testid="holdout-banner">
                <div className="mono fs-chrome">Locked from <b>{d.holdout.default_start ?? "—"}</b>: no research run may read it (the dashboard refuses). One final run per prereg, after §6.2 passes.</div>
                {d.holdout.strategies.map((s) => (
                  <div key={s.strategy_id} className="mono fs-micro" data-testid={`holdout-${s.strategy_id}`}>
                    {s.strategy_id} → {s.prereg} · from {s.holdout_start} · <span className={gateTone(s.status)}>{GATE_WORD[s.status]}</span>{s.ui_reads > 0 ? ` · ${s.ui_reads} dashboard read${s.ui_reads === 1 ? "" : "s"} logged` : ""}
                  </div>
                ))}
              </div>
            </Panel>
          </HCell>
          {d.preregs.map((c) => <HCell key={c.id} span={6}><Card c={c} onDoc={setDoc} /></HCell>)}
          <HCell span={12}>
            <Panel title="ACCEPTED SIGNALS (REGISTER)">
              {d.register.length === 0 ? <div className="mono muted">No signal accepted yet.</div> : (
                <table className="term-table" data-testid="register">
                  <thead><tr><th>SIGNAL</th><th>V</th><th>HORIZON</th><th>KIND</th><th>ACCEPTED</th><th>EVIDENCE</th></tr></thead>
                  <tbody>{d.register.map((r) => (
                    <tr key={`${r.id}-${r.version}`} title={r.rationale}>
                      <td className="mono cyan">{r.id}</td><td className="mono r">{r.version}</td><td className="mono r">{r.horizon}d</td><td className="mono">{r.kind}</td><td className="mono">{r.accepted}</td>
                      <td><button className="btn btn-xs" onClick={() => setDoc({ kind: "report", id: r.evidence.split("/").pop() ?? r.evidence })}>REPORT</button></td>
                    </tr>
                  ))}</tbody>
                </table>
              )}
            </Panel>
          </HCell>
          {doc && <HCell span={12}><DocViewer doc={doc} onClose={() => setDoc(null)} /></HCell>}
        </HGrid>
      )}
    </div>
  );
}
