import { useEffect, useRef, useState, type ReactNode } from "react";

function useFocusAndEscape(inputRef: React.RefObject<HTMLInputElement>, onCancel: () => void) {
  useEffect(() => {
    inputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onCancel();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [inputRef, onCancel]);
}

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
  const inputRef = useRef<HTMLInputElement>(null);
  useFocusAndEscape(inputRef, onCancel);
  const dangerColor = danger ? "var(--neg)" : undefined;
  return (
    <div className="modal-backdrop" role="presentation" onClick={(e) => e.target === e.currentTarget && onCancel()}>
      <div className="modal-box" role="dialog" aria-modal="true" aria-label={title} style={{ maxWidth: 520, borderColor: dangerColor }}>
        <div className="panel-head" style={{ color: dangerColor }}><span>{title}</span></div>
        <div className="panel-body stack">
          {children}
          <label className="u-d-flex u-fd-column u-gap-3px">
            <span className="muted mono fs-micro">TYPE <b>{phrase}</b> TO CONFIRM</span>
            <input ref={inputRef} className="input" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={phrase} />
          </label>
          <div className="u-d-flex u-jc-flex-end u-gap-8px">
            <button className="btn" onClick={onCancel}>CANCEL</button>
            <button className={`btn ${danger ? "btn-neg" : "btn-amber"}`} disabled={typed !== phrase || busy} onClick={onConfirm}>{actionLabel}</button>
          </div>
        </div>
      </div>
    </div>
  );
}
