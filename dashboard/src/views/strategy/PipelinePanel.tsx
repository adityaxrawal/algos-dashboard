import { useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Panel } from "../../components/ui";
import type { WorkspaceId } from "../../types/terminal";
import { buildPipeline, type PipelineStep, type StepState } from "../../utils/pipeline";

const MARK: Record<StepState, string> = { done: "✓", active: "▶", todo: "○", blocked: "✕", unknown: "…" };

function Step({ step, isNext, onGo }: { step: PipelineStep; isNext: boolean; onGo: (ws: WorkspaceId) => void }) {
  return (
    <li className={`pipe-step pipe-${step.state}${isNext ? " pipe-next" : ""}`} aria-label={`${step.label}: ${step.state}`}>
      <div className="pipe-head">
        <span className="pipe-mark">{MARK[step.state]}</span>
        <span className="pipe-label">{step.label}</span>
        {step.optional && <span className="pipe-opt">REC</span>}
      </div>
      <div className="pipe-detail mono">{step.detail}</div>
      {step.id !== "live" && step.id !== "review" && (
        <button className={`btn btn-xs${isNext ? " btn-amber" : ""}`} onClick={() => onGo(step.workspace)}>
          {step.state === "done" ? "OPEN" : "GO"}
        </button>
      )}
    </li>
  );
}

/**
 * Strategy → backtest → research → paper → review → live for one strategy. It only presents facts the API already serves
 * (runs, research history, promotion status); the live gate itself stays server-side (`promotion.passed`).
 */
export function PipelinePanel({ strategyId, onGo }: { strategyId: string; onGo: (ws: WorkspaceId) => void }) {
  const btQ = useQuery({ queryKey: ["v1", "backtests", "pipeline", strategyId], queryFn: () => v1.backtests({ strategy: strategyId, limit: 100 }) });
  const resQ = useQuery({ queryKey: ["v1", "research", "list"], queryFn: v1.researchList });
  const promoQ = useQuery({ queryKey: ["v1", "promotion", strategyId], queryFn: () => v1.promotion(strategyId) });
  const pipeline = buildPipeline({
    backtests: btQ.data?.items ?? [],
    research: (resQ.data?.items ?? []).filter((r) => r.strategy_id === strategyId),
    promotion: promoQ.data,
  });
  const err = btQ.error ?? resQ.error ?? promoQ.error;
  return (
    <Panel title="PIPELINE — BUILD → VALIDATE → PAPER → REVIEW → LIVE" aria-label="Strategy pipeline">
      <div className="stack-sm">
        {err && <ErrorCard err={err} onRetry={() => { void btQ.refetch(); void resQ.refetch(); void promoQ.refetch(); }} />}
        <ol className="pipe">
          {pipeline.steps.map((s) => <Step key={s.id} step={s} isNext={pipeline.next?.id === s.id} onGo={onGo} />)}
        </ol>
        <div className="mono fs-chrome muted">
          {pipeline.next
            ? <>NEXT: <b className="amber">{pipeline.next.label}</b> — {pipeline.next.detail}</>
            : pipeline.steps.find((s) => s.id === "live")?.state === "done"
            ? <span className="pos">Gate passed — this strategy may go live (typed confirmation still applies).</span>
            : "Research is recommended but does not gate live; the gate is the paper sessions plus an approved review."}
        </div>
      </div>
    </Panel>
  );
}
