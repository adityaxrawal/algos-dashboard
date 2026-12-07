import { useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Panel } from "../../components/ui";
import type { WorkspaceId } from "../../types/terminal";
import { buildPipeline, type PromotionStep, type StepState } from "../../utils/pipeline";

const MARK: Record<StepState, string> = { done: "✓", active: "▶", todo: "○", blocked: "✕", unknown: "…" };

const HIDDEN_STEP_ACTIONS = new Set(["live", "review"]);

function StepAction({ step, isNext, onGo }: { step: PromotionStep; isNext: boolean; onGo: (ws: WorkspaceId) => void }) {
  if (HIDDEN_STEP_ACTIONS.has(step.id)) return null;
  const nextCls = isNext ? " btn-amber" : "";
  const label = step.state === "done" ? "OPEN" : "GO";
  return <button className={`btn btn-xs${nextCls}`} onClick={() => onGo(step.workspace)}>{label}</button>;
}

function Step({ step, isNext, onGo }: { step: PromotionStep; isNext: boolean; onGo: (ws: WorkspaceId) => void }) {
  return (
    <li className={`pipe-step pipe-${step.state}${isNext ? " pipe-next" : ""}`} aria-label={`${step.label}: ${step.state}`}>
      <div className="pipe-head">
        <span className="pipe-mark">{MARK[step.state]}</span>
        <span className="pipe-label">{step.label}</span>
        {step.optional && <span className="pipe-opt">REC</span>}
      </div>
      <div className="pipe-detail mono">{step.detail}</div>
      <StepAction step={step} isNext={isNext} onGo={onGo} />
    </li>
  );
}

function PipelineNextHint({ next, steps }: { next: PromotionStep | null; steps: PromotionStep[] }) {
  if (next) return <>NEXT: <b className="amber">{next.label}</b> — {next.detail}</>;
  const liveDone = steps.find((s) => s.id === "live")?.state === "done";
  if (liveDone) return <span className="pos">Gate passed — this strategy may go live (typed confirmation still applies).</span>;
  return <>Research is recommended but does not gate live; the gate is the paper sessions plus an approved review.</>;
}

function usePipelineQueries(strategyId: string) {
  const btQ = useQuery({ queryKey: ["v1", "backtests", "pipeline", strategyId], queryFn: () => v1.backtests({ strategy: strategyId, limit: 100 }) });
  const resQ = useQuery({ queryKey: ["v1", "research", "list"], queryFn: v1.researchList });
  const promoQ = useQuery({ queryKey: ["v1", "promotion", strategyId], queryFn: () => v1.promotion(strategyId) });
  return { btQ, resQ, promoQ };
}

const itemsOrEmpty = <T,>(data: { items: T[] } | undefined): T[] => (data ? data.items : []);
const firstError = (errors: unknown[]) => errors.find(Boolean) ?? null;

function usePipelineState(strategyId: string) {
  const { btQ, resQ, promoQ } = usePipelineQueries(strategyId);
  const pipeline = buildPipeline({
    backtests: itemsOrEmpty(btQ.data),
    research: itemsOrEmpty(resQ.data).filter((r) => r.strategy_id === strategyId),
    promotion: promoQ.data,
  });
  const err = firstError([btQ.error, resQ.error, promoQ.error]);
  const retryAll = () => { void btQ.refetch(); void resQ.refetch(); void promoQ.refetch(); };
  return { pipeline, err, retryAll };
}

/**
 * Strategy → backtest → research → paper → review → live for one strategy. It only presents facts the API already serves
 * (runs, research history, promotion status); the live gate itself stays server-side (`promotion.passed`).
 */
export function PipelinePanel({ strategyId, onGo }: { strategyId: string; onGo: (ws: WorkspaceId) => void }) {
  const { pipeline, err, retryAll } = usePipelineState(strategyId);
  return (
    <Panel title="PIPELINE — BUILD → VALIDATE → PAPER → REVIEW → LIVE" aria-label="Strategy pipeline">
      <div className="stack-sm">
        {err && <ErrorCard err={err} onRetry={retryAll} />}
        <ol className="pipe">
          {pipeline.steps.map((s) => <Step key={s.id} step={s} isNext={pipeline.next?.id === s.id} onGo={onGo} />)}
        </ol>
        <div className="mono fs-chrome muted">
          <PipelineNextHint next={pipeline.next} steps={pipeline.steps} />
        </div>
      </div>
    </Panel>
  );
}
