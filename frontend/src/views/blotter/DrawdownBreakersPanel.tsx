import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type DrawdownBreaker } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { Loading } from "../../components/ui/States";
import { BREAKERS_KEY, useBreakers } from "../../hooks/useBreakers";
import { useTerminalStore } from "../../store/terminalStore";
import { fmtDec } from "../../utils/decimalFormat";

function breakerTone(tripped: boolean, pct: number) {
  if (tripped) return "neg";
  return pct >= 70 ? "amber" : "pos";
}

function BreakerTitle({ label, tripped }: { label: string; tripped: boolean }) {
  return (
    <div className="kpi-label u-d-flex u-jc-space-between u-ai-center">
      <span>{label}</span>
      {tripped && <span className="badge badge-neg">TRIPPED</span>}
    </div>
  );
}

function BreakerTile({ b, onRelease }: { b: DrawdownBreaker; onRelease: () => void }) {
  const pct = Math.min(100, Math.round((b.drawdown_pct / b.limit_pct) * 100));
  const tone = breakerTone(b.tripped, pct);
  const borderStyle = b.tripped ? { borderColor: "var(--neg)" } : undefined;
  return (
    <div className="kpi-box" style={borderStyle}>
      <BreakerTitle label={b.label} tripped={b.tripped} />
      <div className={`kpi-val ${tone}`}>
        {b.drawdown_pct.toFixed(2)}% / {b.limit_pct.toFixed(0)}%
      </div>
      <div className="kpi-sub">
        peak {fmtDec(b.peak_equity, { inr: true, dp: 0 })} ({b.peak_date ?? "—"}) · {fmtDec(b.inr_to_stop, { inr: true, dp: 0 })} to stop
      </div>
      {b.tripped && (
        <button type="button" className="btn btn-xs btn-neg u-mt-4px" onClick={onRelease} aria-label={`RELEASE ${b.label} BREAKER`}>RELEASE BREAKER</button>
      )}
    </div>
  );
}

function BreakersStrip({ items, onSelect }: { items: DrawdownBreaker[]; onSelect: (b: DrawdownBreaker) => void }) {
  if (items.length === 0) return null;
  return (
    <div className="kpi-strip">
      {items.map((b) => <BreakerTile key={b.scope} b={b} onRelease={() => onSelect(b)} />)}
    </div>
  );
}

function DrawdownBreakersBody({
  q,
  onSelect,
}: {
  q: { isPending: boolean; isError: boolean; error: unknown; data?: { items: DrawdownBreaker[] }; refetch: () => Promise<unknown> };
  onSelect: (b: DrawdownBreaker) => void;
}) {
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data) return null;
  return <BreakersStrip items={q.data.items} onSelect={onSelect} />;
}

function ReleaseBreakerDialog({
  target,
  reason,
  setReason,
  pending,
  onConfirm,
  onCancel,
}: {
  target: DrawdownBreaker | null;
  reason: string;
  setReason: (v: string) => void;
  pending: boolean;
  onConfirm: (b: DrawdownBreaker) => void;
  onCancel: () => void;
}) {
  if (!target) return null;
  const busy = pending || reason.trim().length < 10;
  return (
    <TypedConfirm
      title={`RELEASE ${target.label} BREAKER`}
      phrase={target.release_phrase}
      actionLabel="RELEASE BREAKER"
      busy={busy}
      onConfirm={() => onConfirm(target)}
      onCancel={onCancel}
    >
      <label className="u-d-flex u-fd-column u-gap-3px">
        <span className="mono fs-chrome">
          Drawdown was {target.drawdown_pct.toFixed(2)}% (limit {target.limit_pct.toFixed(0)}%). Enter a reason (≥ 10 chars):
        </span>
        <input className="input" placeholder="Reason for releasing breaker (≥ 10 chars)" value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
    </TypedConfirm>
  );
}

/** M21/MIS-4: account (15%), equity sleeve (15%), and F&O sleeve (20%) drawdown breakers with typed release. */
export function DrawdownBreakersPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useBreakers();
  const [target, setTarget] = useState<DrawdownBreaker | null>(null);
  const [reason, setReason] = useState("");
  const releaseM = useMutation({
    mutationFn: (b: DrawdownBreaker) => v1.releaseBreaker(b.scope, { typed: b.release_phrase, reason }),
    onSuccess: (b) => {
      showToast(`${b.label} breaker released`, "ok");
      setTarget(null);
      setReason("");
      void qc.invalidateQueries({ queryKey: BREAKERS_KEY });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });

  return (
    <div className="panel" data-testid="drawdown-breakers">
      <div className="panel-head">
        <span>DRAWDOWN BREAKERS (M21)</span>
        <span className="muted mono fs-micro">live only · account 15% · equity 15% · F&amp;O 20%</span>
      </div>
      <div className="panel-body">
        <DrawdownBreakersBody q={q} onSelect={setTarget} />
      </div>
      <ReleaseBreakerDialog
        target={target} reason={reason} setReason={setReason}
        pending={releaseM.isPending} onConfirm={(b) => releaseM.mutate(b)}
        onCancel={() => { setTarget(null); setReason(""); }}
      />
    </div>
  );
}
