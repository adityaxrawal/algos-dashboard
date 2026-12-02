import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/client";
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

/** Strategy library (F2) — STR-01..07 + the promotion gate (20 paper sessions + approved review before live). */

function Promotion({ strategyId }: { strategyId: string }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "promotion", strategyId], queryFn: () => v1.promotion(strategyId) });
  const [reviewer, setReviewer] = useState("");
  const [notes, setNotes] = useState("");
  const review = useMutation({
    mutationFn: (decision: "approve" | "reject") => v1.promotionReview(strategyId, { decision, reviewer: reviewer.trim(), notes: notes.trim() }),
    onSuccess: (s) => { qc.setQueryData(["v1", "promotion", strategyId], s); setNotes(""); showToast(`Review recorded (${s.review?.decision})`, "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const p = q.data;
  return (
    <div className="panel" aria-label="Promotion gate">
      <div className="panel-head"><span>PROMOTION GATE (PAPER → LIVE)</span>
        {p && <span className={`badge ${p.passed ? "badge-pos" : "badge-neg"}`}>{p.passed ? "LIVE ALLOWED" : "LIVE BLOCKED"}</span>}
      </div>
      <div className="panel-body u-d-flex u-fd-column u-gap-6px">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {p && (
          <>
            <div className="mono fs-chrome">
              Qualifying paper sessions: <b>{p.sessions}/{p.required_sessions}</b> (a trading day with the deployment running ≥ {p.min_session_minutes} min and no error).<br />
              Latest review: {p.review ? <><b className={p.review.decision === "approve" ? "pos" : "neg"}>{p.review.decision.toUpperCase()}</b> by {p.review.reviewer} ({p.review.created_at}) — {p.review.notes}</> : "none"}
            </div>
            <div className="u-d-flex u-gap-6px u-fw-wrap">
              <input className="input u-w-140px" placeholder="reviewer" value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
              <input className="input u-flex-1 u-minw-240px" placeholder="review notes (≥ 10 chars)" value={notes} onChange={(e) => setNotes(e.target.value)} />
              <button className="btn btn-xs btn-amber" disabled={!reviewer.trim() || notes.trim().length < 10 || p.sessions < p.required_sessions || review.isPending} onClick={() => review.mutate("approve")}>APPROVE</button>
              <button className="btn btn-xs btn-neg" disabled={!reviewer.trim() || notes.trim().length < 10 || review.isPending} onClick={() => review.mutate("reject")}>REJECT</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function Detail({ strategyId }: { strategyId: string }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const qc = useQueryClient();
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [presetId, setPresetId] = useState("");
  const [name, setName] = useState("");
  const schemaQ = useQuery({ queryKey: ["v1", "strategy-schema", strategyId], queryFn: () => v1.strategySchema(strategyId) });
  const presetsQ = useQuery({ queryKey: ["v1", "presets", strategyId], queryFn: () => v1.presets(strategyId) });
  useEffect(() => { if (schemaQ.data) { setParams({ ...schemaQ.data.defaults }); setPresetId(""); } }, [schemaQ.data]);
  const presets: PresetRow[] = presetsQ.data?.items ?? [];
  const current = presets.find((p) => p.preset_id === presetId);
  const done = (msg: string) => { showToast(msg, "ok"); void qc.invalidateQueries({ queryKey: ["v1", "presets", strategyId] }); };
  const fail = (e: unknown) => showToast(formatError(e), "err");
  const save = useMutation({ mutationFn: () => v1.createPreset(strategyId, name.trim(), params), onSuccess: (p) => { setPresetId(p.preset_id); setName(""); done("Preset saved"); }, onError: fail });
  const overwrite = useMutation({ mutationFn: () => v1.updatePreset(strategyId, presetId, { params }), onSuccess: () => done("Preset updated"), onError: fail });
  const rename = useMutation({ mutationFn: () => v1.updatePreset(strategyId, presetId, { name: name.trim() }), onSuccess: () => { setName(""); done("Preset renamed"); }, onError: fail });
  const del = useMutation({ mutationFn: () => v1.deletePreset(strategyId, presetId), onSuccess: () => { setPresetId(""); done("Preset deleted"); }, onError: fail });
  const goto = (ws: WorkspaceId) => {
    const url = new URL(window.location.href);
    url.searchParams.set("strategy", strategyId);
    if (presetId) url.searchParams.set("preset", presetId); else url.searchParams.delete("preset");
    window.history.replaceState(null, "", url);
    setWorkspace(ws);
  };
  return (
    <HGrid>
      <HCell span={12}>
      <PipelinePanel strategyId={strategyId} onGo={(ws) => (ws === "F2_STRATEGY" ? document.querySelector("[aria-label='Promotion gate']")?.scrollIntoView({ block: "center" }) : goto(ws))} />
      </HCell>
      <HCell span={8}>
      <div className="panel">
        <div className="panel-head"><span>{strategyId} — PARAMETERS &amp; PRESETS</span>
          <div className="u-d-flex u-gap-6px">
            <button className="btn btn-xs" onClick={() => goto("F4_BACKTEST")}>USE IN BACKTEST</button>
            <button className="btn btn-xs btn-amber" onClick={() => goto("F1_FLEET")}>DEPLOY</button>
          </div>
        </div>
        <div className="panel-body u-d-flex u-fd-column u-gap-8px">
          {schemaQ.isError && <ErrorCard err={schemaQ.error} onRetry={() => void schemaQ.refetch()} />}
          {schemaQ.data && <SchemaForm properties={schemaQ.data.schema.properties ?? {}} value={params} onChange={setParams} />}
          <div className="u-d-flex u-gap-6px u-fw-wrap u-ai-center">
            <select className="select" aria-label="preset" value={presetId} onChange={(e) => { setPresetId(e.target.value); const p = presets.find((x) => x.preset_id === e.target.value); if (p) setParams({ ...(schemaQ.data?.defaults ?? {}), ...p.params }); }}>
              <option value="">— defaults —</option>
              {presets.map((p) => <option key={p.preset_id} value={p.preset_id}>{p.name}</option>)}
            </select>
            <input className="input u-w-180px" aria-label="preset name" placeholder="preset name" value={name} onChange={(e) => setName(e.target.value)} />
            <button className="btn btn-xs btn-amber" disabled={!name.trim() || save.isPending} onClick={() => save.mutate()}>SAVE AS</button>
            <button className="btn btn-xs" disabled={!current || overwrite.isPending} onClick={() => overwrite.mutate()}>UPDATE SELECTED</button>
            <button className="btn btn-xs" disabled={!current || !name.trim() || rename.isPending} onClick={() => rename.mutate()}>RENAME</button>
            <button className="btn btn-xs btn-neg" disabled={!current || del.isPending} onClick={() => { if (window.confirm(`Delete preset "${current?.name}"?`)) del.mutate(); }}>DELETE</button>
          </div>
        </div>
      </div>
      </HCell>
      <HCell span={4}><Promotion strategyId={strategyId} /></HCell>
    </HGrid>
  );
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
          {q.isPending && <Loading />}
          {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
          {q.isSuccess && q.data.items.length === 0 && (
            <div className="mono muted u-fs-chrome u-lh-1-6">
              No strategies registered yet. Strategies install as plugins — see docs/guides/strategy-plugins.md.
            </div>
          )}
          {q.data?.items.length ? (
            <div className="table-wrap"><table className="term-table">
              <thead><tr><th>ID</th><th>NAME</th><th>VERSION</th><th>SUMMARY</th></tr></thead>
              <tbody>
                {q.data.items.map((s) => (
                  <tr key={s.strategy_id} className={selected === s.strategy_id ? "active" : ""} style={{ cursor: "pointer" }} onClick={() => setSelected(s.strategy_id)}>
                    <td className="mono cyan">{s.strategy_id}</td><td className="mono">{s.name}</td>
                    <td className="mono">{s.version}</td><td className="mono muted">{s.summary}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          ) : null}
        </div>
      </div>
      </HCell>
      <HCell span={4}><NewStrategyPanel /></HCell>
      </HGrid>
      {selected && <Detail key={selected} strategyId={selected} />}
    </div>
  );
}
