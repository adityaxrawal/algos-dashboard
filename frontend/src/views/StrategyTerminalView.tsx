import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/errors";
import { v1, type PresetRow } from "../api/v1";
import { NewStrategyPanel } from "./NewStrategyPanel";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useUrlState } from "../hooks/useUrlState";
import { useTerminalStore } from "../store/terminalStore";
import { SchemaForm } from "./backtest/SchemaForm";
import { PipelinePanel } from "./strategy/PipelinePanel";
import type { WorkspaceId } from "../types/terminal";
import { HCell, HGrid } from "../components/ui";
import { Loading } from "../components/ui/States";
import { approveBlocker, fmtBps } from "../utils/promotion";

/** Strategy library (F2) — STR-01..07 + the promotion gate (20 paper sessions + approved review before live). */

type PromotionData = Awaited<ReturnType<typeof v1.promotion>>;

function LatestReviewLine({ review }: { review: PromotionData["review"] }) {
  if (!review) return <>none</>;
  const cls = review.decision === "approve" ? "pos" : "neg";
  return (
    <>
      <b className={cls}>{review.decision.toUpperCase()}</b> by {review.reviewer} ({review.created_at}) — {review.notes}
    </>
  );
}

/** M31.4: the newest gated paper deployment of each line — measured slippage vs the baseline's model, and drift. */
function PaperChecksTable({ strategyId, c }: { strategyId: string; c: NonNullable<PromotionData["paper_checks"]> }) {
  const qc = useQueryClient();
  const showToast = useTerminalStore((s) => s.showToast);
  const base = useMutation({
    mutationFn: () => v1.promotionBaseline(strategyId),
    onSuccess: (r) => {
      const n = r.items.filter((i) => i.queued).length;
      showToast(n ? `${n} baseline backtest(s) queued` : r.items[0]?.why ?? "nothing to re-run", n ? "ok" : "info");
      void qc.invalidateQueries({ queryKey: ["v1", "promotion", strategyId] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const limit = c.slippage_limit ?? 1.5;
  return (
    <div className="u-d-flex u-fd-column u-gap-6px" data-testid="paper-checks">
      <div className="u-d-flex u-gap-6px u-ai-center">
        <span className="mono fs-chrome">PAPER CHECKS (§6.4): measured slippage ≤ {limit}× the baseline&apos;s model over ≥ {c.min_trades ?? 5} trades; drift vs the gated config re-run</span>
        <span className="u-flex-1" />
        <button type="button" className="btn btn-xs" disabled={base.isPending || c.deployments.length === 0} onClick={() => base.mutate()}>
          {base.isPending ? "QUEUEING…" : "RUN BASELINE"}
        </button>
      </div>
      {c.deployments.length > 0 && (
        <table className="term-table">
          <thead><tr><th>DEPLOYMENT</th><th>LINE</th><th>TRADES</th><th>MEASURED</th><th>PAPER</th><th>MODEL</th><th>RATIO</th><th>BASELINE</th><th>DRIFT</th></tr></thead>
          <tbody>
            {c.deployments.map((d) => (
              <tr key={d.deployment_id}>
                <td className="mono">{d.deployment_id}</td>
                <td className="mono">{d.gate ? `${d.gate.prereg}${d.gate.underlying ? ` ${d.gate.underlying}` : ""}` : "—"}</td>
                <td className="mono">{d.trades}</td>
                <td className="mono">{d.measured_fills}</td>
                <td className="mono">{fmtBps(d.paper_slippage_bps)}</td>
                <td className="mono">{fmtBps(d.model_slippage_bps)}</td>
                <td className={`mono ${d.slippage_ratio != null && d.slippage_ratio > limit ? "neg" : ""}`}>{d.slippage_ratio == null ? "—" : `${d.slippage_ratio.toFixed(2)}×`}</td>
                <td className="mono" title={d.baseline?.error ?? d.baseline?.window ?? ""}>{d.baseline ? `${d.baseline.state} ${d.baseline.run_id}` : "not run"}</td>
                <td>{d.flags.length === 0 ? <span className="muted">—</span> : d.flags.map((f) => (
                  <span key={f.id} className={`badge ${f.level === "bad" ? "badge-neg" : f.level === "warn" ? "badge-amber" : "badge-muted"}`} title={f.text}>{f.id}</span>
                ))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {c.blocked.map((b) => <div key={b} className="mono amber fs-chrome">✕ {b}</div>)}
      {c.bad_flags.map((f) => <div key={`${f.deployment_id}-${f.id}`} className="mono neg fs-chrome">BAD · {f.deployment_id} · {f.text}</div>)}
    </div>
  );
}

function PromotionBody({
  p,
  reviewer,
  setReviewer,
  notes,
  setNotes,
  busy,
  onReview,
  explanation,
  setExplanation,
}: {
  p: PromotionData;
  reviewer: string;
  setReviewer: (v: string) => void;
  notes: string;
  setNotes: (v: string) => void;
  busy: boolean;
  onReview: (decision: "approve" | "reject") => void;
  explanation: string;
  setExplanation: (v: string) => void;
}) {
  const formInvalid = !reviewer.trim() || notes.trim().length < 10 || busy;
  const blocker = approveBlocker(p, explanation);
  return (
    <>
      <div className="mono fs-chrome">
        Qualifying paper sessions: <b>{p.sessions}/{p.required_sessions}</b> (a trading day with the deployment running ≥ {p.min_session_minutes} min and no error).<br />
        Latest review: <LatestReviewLine review={p.review} />
        {p.review?.drift_explanation && <><br />Drift explanation: {p.review.drift_explanation}</>}
      </div>
      {p.paper_checks?.applies && <PaperChecksTable strategyId={p.strategy_id} c={p.paper_checks} />}
      {p.paper_checks?.needs_explanation && (
        <label className="u-d-flex u-fd-column u-gap-3px"><span className="muted mono fs-micro">DRIFT EXPLANATION</span>
          <textarea className="input" rows={2}
            placeholder={`why the 'bad' drift flags are acceptable (≥ ${p.paper_checks.explanation_min ?? 20} chars) — stored with the review`}
            value={explanation} onChange={(e) => setExplanation(e.target.value)} /></label>
      )}
      <div className="u-d-flex u-gap-6px u-fw-wrap">
        <label className="u-d-flex u-fd-column u-gap-3px u-w-140px"><span className="muted mono fs-micro">REVIEWER</span>
          <input className="input" placeholder="your name" value={reviewer} onChange={(e) => setReviewer(e.target.value)} /></label>
        <label className="u-d-flex u-fd-column u-gap-3px u-flex-1 u-minw-240px"><span className="muted mono fs-micro">REVIEW NOTES</span>
          <input className="input" placeholder="≥ 10 chars" value={notes} onChange={(e) => setNotes(e.target.value)} /></label>
        <button className="btn btn-xs btn-amber" disabled={formInvalid || blocker !== null} title={blocker ?? ""} onClick={() => onReview("approve")}>APPROVE</button>
        <button className="btn btn-xs btn-neg" disabled={formInvalid} onClick={() => onReview("reject")}>REJECT</button>
      </div>
    </>
  );
}

function PromotionBadge({ passed }: { passed: boolean }) {
  return <span className={`badge ${passed ? "badge-pos" : "badge-neg"}`}>{passed ? "LIVE ALLOWED" : "LIVE BLOCKED"}</span>;
}

function Promotion({ strategyId }: { strategyId: string }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "promotion", strategyId], queryFn: () => v1.promotion(strategyId) });
  const [reviewer, setReviewer] = useState("");
  const [notes, setNotes] = useState("");
  const [explanation, setExplanation] = useState("");
  const review = useMutation({
    mutationFn: (decision: "approve" | "reject") => v1.promotionReview(strategyId, {
      decision, reviewer: reviewer.trim(), notes: notes.trim(), ...(explanation.trim() ? { drift_explanation: explanation.trim() } : {}),
    }),
    onSuccess: (s) => {
      void qc.invalidateQueries({ queryKey: ["v1", "promotion", strategyId] });
      setNotes("");
      setExplanation("");
      showToast(`Review recorded (${s.review?.decision})`, "ok");
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const p = q.data;
  return (
    <div className="panel" aria-label="Promotion gate">
      <div className="panel-head"><span>PROMOTION GATE (PAPER → LIVE)</span>
        {p && <PromotionBadge passed={p.passed} />}
      </div>
      <div className="panel-body u-d-flex u-fd-column u-gap-6px">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {p && (
          <PromotionBody
            p={p} reviewer={reviewer} setReviewer={setReviewer}
            notes={notes} setNotes={setNotes} busy={review.isPending}
            onReview={(d) => review.mutate(d)} explanation={explanation} setExplanation={setExplanation}
          />
        )}
      </div>
    </div>
  );
}

type PresetToolbarProps = {
  presets: PresetRow[];
  presetId: string;
  name: string;
  setName: (v: string) => void;
  onSelectPreset: (id: string) => void;
  onSave: () => void;
  onOverwrite: () => void;
  onRename: () => void;
  onDelete: (presetName: string) => void;
  savePending: boolean;
  overwritePending: boolean;
  renamePending: boolean;
  delPending: boolean;
};

const needsBoth = (a: boolean, b: boolean) => a || b;

function getPresetButtonDisabled(current: PresetRow | undefined, hasName: boolean, p: PresetToolbarProps) {
  const noCurrent = !current;
  return {
    save: needsBoth(!hasName, p.savePending),
    overwrite: needsBoth(noCurrent, p.overwritePending),
    rename: needsBoth(noCurrent || !hasName, p.renamePending),
    del: needsBoth(noCurrent, p.delPending),
  };
}

function PresetActionButtons({
  current,
  hasName,
  p,
}: {
  current: PresetRow | undefined;
  hasName: boolean;
  p: PresetToolbarProps;
}) {
  const disabled = getPresetButtonDisabled(current, hasName, p);
  const handleDelete = () => { if (current) p.onDelete(current.name); };
  return (
    <>
      <button className="btn btn-xs btn-amber" disabled={disabled.save} onClick={p.onSave}>SAVE AS</button>
      <button className="btn btn-xs" disabled={disabled.overwrite} onClick={p.onOverwrite}>UPDATE SELECTED</button>
      <button className="btn btn-xs" disabled={disabled.rename} onClick={p.onRename}>RENAME</button>
      <button className="btn btn-xs btn-neg" disabled={disabled.del} onClick={handleDelete}>DELETE</button>
    </>
  );
}

function PresetToolbar(p: PresetToolbarProps) {
  const current = p.presets.find((row) => row.preset_id === p.presetId);
  return (
    <div className="u-d-flex u-gap-6px u-fw-wrap u-ai-center">
      <select className="select" aria-label="preset" value={p.presetId} onChange={(e) => p.onSelectPreset(e.target.value)}>
        <option value="">— defaults —</option>
        {p.presets.map((row) => <option key={row.preset_id} value={row.preset_id}>{row.name}</option>)}
      </select>
      <input className="input u-w-180px" aria-label="preset name" placeholder="preset name" value={p.name} onChange={(e) => p.setName(e.target.value)} />
      <PresetActionButtons current={current} hasName={Boolean(p.name.trim())} p={p} />
    </div>
  );
}

function navigateToStrategy(strategyId: string, presetId: string) {
  const url = new URL(window.location.href);
  url.searchParams.set("strategy", strategyId);
  if (presetId) url.searchParams.set("preset", presetId);
  else url.searchParams.delete("preset");
  window.history.replaceState(null, "", url);
}

function usePresetManager(
  strategyId: string,
  params: Record<string, unknown>,
  setParams: (v: Record<string, unknown>) => void,
  defaults: Record<string, unknown> | undefined,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const [presetId, setPresetId] = useState("");
  const [name, setName] = useState("");
  const presetsQ = useQuery({ queryKey: ["v1", "presets", strategyId], queryFn: () => v1.presets(strategyId) });
  const presets: PresetRow[] = presetsQ.data?.items ?? [];
  const done = (msg: string) => { showToast(msg, "ok"); void qc.invalidateQueries({ queryKey: ["v1", "presets", strategyId] }); };
  const fail = (e: unknown) => showToast(formatError(e), "err");
  const save = useMutation({ mutationFn: () => v1.createPreset(strategyId, name.trim(), params), onSuccess: (p) => { setPresetId(p.preset_id); setName(""); done("Preset saved"); }, onError: fail });
  const overwrite = useMutation({ mutationFn: () => v1.updatePreset(strategyId, presetId, { params }), onSuccess: () => done("Preset updated"), onError: fail });
  const rename = useMutation({ mutationFn: () => v1.updatePreset(strategyId, presetId, { name: name.trim() }), onSuccess: () => { setName(""); done("Preset renamed"); }, onError: fail });
  const del = useMutation({ mutationFn: () => v1.deletePreset(strategyId, presetId), onSuccess: () => { setPresetId(""); done("Preset deleted"); }, onError: fail });
  const selectPreset = (id: string) => {
    setPresetId(id);
    const p = presets.find((x) => x.preset_id === id);
    if (p) setParams({ ...(defaults ?? {}), ...p.params });
  };
  return { presets, presetId, setPresetId, name, setName, save, overwrite, rename, del, selectPreset };
}

function ParametersPanel({
  strategyId,
  schemaQ,
  params,
  setParams,
  mgr,
  goto,
}: {
  strategyId: string;
  schemaQ: { isError: boolean; error: unknown; data?: { schema: { properties?: Record<string, unknown> } }; refetch: () => Promise<unknown> };
  params: Record<string, unknown>;
  setParams: (v: Record<string, unknown>) => void;
  mgr: ReturnType<typeof usePresetManager>;
  goto: (ws: WorkspaceId) => void;
}) {
  return (
    <div className="panel">
      <div className="panel-head">
        <span>{strategyId} — PARAMETERS &amp; PRESETS</span>
        <div className="u-d-flex u-gap-6px">
          <button className="btn btn-xs" onClick={() => goto("F4_BACKTEST")}>USE IN BACKTEST</button>
          <button className="btn btn-xs btn-amber" onClick={() => goto("F1_FLEET")}>DEPLOY</button>
        </div>
      </div>
      <div className="panel-body u-d-flex u-fd-column u-gap-8px">
        {schemaQ.isError && <ErrorCard err={schemaQ.error} onRetry={() => void schemaQ.refetch()} />}
        {schemaQ.data && <SchemaForm properties={(schemaQ.data.schema.properties ?? {}) as Parameters<typeof SchemaForm>[0]["properties"]} value={params} onChange={setParams} />}
        <PresetToolbar
          presets={mgr.presets} presetId={mgr.presetId} name={mgr.name} setName={mgr.setName}
          onSelectPreset={mgr.selectPreset}
          onSave={() => mgr.save.mutate()} onOverwrite={() => mgr.overwrite.mutate()} onRename={() => mgr.rename.mutate()}
          onDelete={(pName) => { if (window.confirm(`Delete preset "${pName}"?`)) mgr.del.mutate(); }}
          savePending={mgr.save.isPending} overwritePending={mgr.overwrite.isPending}
          renamePending={mgr.rename.isPending} delPending={mgr.del.isPending}
        />
      </div>
    </div>
  );
}

function Detail({ strategyId }: { strategyId: string }) {
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const [params, setParams] = useState<Record<string, unknown>>({});
  const schemaQ = useQuery({ queryKey: ["v1", "strategy-schema", strategyId], queryFn: () => v1.strategySchema(strategyId) });
  const mgr = usePresetManager(strategyId, params, setParams, schemaQ.data?.defaults);
  const { setPresetId } = mgr;
  useEffect(() => {
    if (!schemaQ.data) return;
    setParams({ ...schemaQ.data.defaults });
    setPresetId("");
  }, [schemaQ.data, setPresetId]);
  const goto = (ws: WorkspaceId) => { navigateToStrategy(strategyId, mgr.presetId); setWorkspace(ws); };
  const handlePipelineGo = (ws: WorkspaceId) => {
    if (ws === "F2_STRATEGY") document.querySelector("[aria-label='Promotion gate']")?.scrollIntoView({ block: "center" });
    else goto(ws);
  };
  return (
    <HGrid>
      <HCell span={12}><PipelinePanel strategyId={strategyId} onGo={handlePipelineGo} /></HCell>
      <HCell span={8}><ParametersPanel strategyId={strategyId} schemaQ={schemaQ} params={params} setParams={setParams} mgr={mgr} goto={goto} /></HCell>
      <HCell span={4}><Promotion strategyId={strategyId} /></HCell>
    </HGrid>
  );
}

function StrategyLibraryTable({ items, selected, onSelect }: { items: { strategy_id: string; name: string; version: string; summary: string }[]; selected: string; onSelect: (id: string) => void }) {
  if (items.length === 0) {
    return (
      <div className="mono muted u-fs-chrome u-lh-1-6">
        No strategies registered yet. Strategies install as plugins — see docs/guides/strategy-plugins.md.
      </div>
    );
  }
  return (
    <div className="table-wrap"><table className="term-table">
      <thead><tr><th>ID</th><th>NAME</th><th>VERSION</th><th>SUMMARY</th></tr></thead>
      <tbody>
        {items.map((s) => (
          <tr key={s.strategy_id} className={selected === s.strategy_id ? "active" : ""} style={{ cursor: "pointer" }} tabIndex={0} onClick={() => onSelect(s.strategy_id)}
            onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(s.strategy_id); } }}>
            <td className="mono cyan">{s.strategy_id}</td><td className="mono">{s.name}</td>
            <td className="mono">{s.version}</td><td className="mono muted">{s.summary}</td>
          </tr>
        ))}
      </tbody>
    </table></div>
  );
}

function StrategyLibraryBody({
  q,
  selected,
  onSelect,
}: {
  q: { isPending: boolean; isError: boolean; error: unknown; data?: { items: { strategy_id: string; name: string; version: string; summary: string }[] }; refetch: () => Promise<unknown> };
  selected: string;
  onSelect: (id: string) => void;
}) {
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data) return null;
  return <StrategyLibraryTable items={q.data.items} selected={selected} onSelect={onSelect} />;
}

export function StrategyTerminalView() {
  const q = useQuery({ queryKey: ["v1", "strategies"], queryFn: v1.strategies });
  const [selected, setSelected] = useUrlState("lib");
  return (
    <div className="stack">
      <HGrid>
        <HCell span={8}>
          <div className="panel">
            <div className="panel-head"><span>STRATEGY LIBRARY</span><span className="muted">F2</span></div>
            <div className="panel-body u-d-flex u-fd-column u-gap-8px">
              <StrategyLibraryBody q={q} selected={selected} onSelect={setSelected} />
            </div>
          </div>
        </HCell>
        <HCell span={4}><NewStrategyPanel /></HCell>
      </HGrid>
      {selected && <Detail key={selected} strategyId={selected} />}
    </div>
  );
}
