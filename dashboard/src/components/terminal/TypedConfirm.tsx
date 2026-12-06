import { useEffect, useState, type ReactNode } from "react";

/**
 * Modal that only enables its action once the operator types an exact phrase
 * (live start "<strategy> LIVE", kill switch "KILL", release "RELEASE", flatten = the symbol).
 */
export function TypedConfirm({
  title,
  phrase,
  children,
  actionLabel,
  danger = true,
  busy = false,
  onConfirm,
  onCancel,
}: {
  title: string;
  phrase: string;
  children?: ReactNode;
  actionLabel: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const [typed, setTyped] = useState("");
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onCancel();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  const ok = typed === phrase;
  return (
    <div className="modal-backdrop" role="presentation" onClick={onCancel}>
      <div className="modal-box" role="dialog" aria-modal="true" aria-label={title} style={{ maxWidth: 520, borderColor: danger ? "var(--neg)" : undefined }} onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { if (e.key === "Escape") onCancel(); }}>
        <div className="panel-head" style={{ color: danger ? "var(--neg)" : undefined }}><span>{title}</span></div>
        <div className="panel-body stack">
          {children}
          <label className="u-d-flex u-fd-column u-gap-3px">
            <span className="muted mono fs-micro">TYPE <b>{phrase}</b> TO CONFIRM</span>
            <input className="input" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={phrase} />
          </label>
          <div className="u-d-flex u-jc-flex-end u-gap-8px">
            <button className="btn" onClick={onCancel}>CANCEL</button>
            <button className={`btn ${danger ? "btn-neg" : "btn-amber"}`} disabled={!ok || busy} onClick={onConfirm}>{actionLabel}</button>
          </div>
        </div>
      </div>
    </div>
  );
}
