import { useEffect, useRef, useState, type ReactNode } from "react";
import { ModalDialog } from "../ui/ModalDialog";

/** Escape is handled by ModalDialog (native `cancel`); here we only pick the initial focus. */
function useInitialFocus(inputRef: React.RefObject<HTMLInputElement>) {
  useEffect(() => {
    inputRef.current?.focus();
  }, [inputRef]);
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
  useInitialFocus(inputRef);
  const dangerColor = danger ? "var(--neg)" : undefined;
  return (
    <ModalDialog ariaLabel={title} onClose={onCancel} style={{ maxWidth: 520, borderColor: dangerColor }}>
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
    </ModalDialog>
  );
}
