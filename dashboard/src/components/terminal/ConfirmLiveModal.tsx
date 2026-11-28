import { useState } from "react";

interface ConfirmLiveModalProps {
  strategy: string;
  onCancel: () => void;
  /** Receives the typed confirmation text ("LIVE") after the user confirms. */
  onConfirm: (confirmText: string) => void | Promise<void>;
}

/** Typed-"LIVE" gate shared by every live-deploy entry point (Fleet matrix + F2 lifecycle). */
export function ConfirmLiveModal({ strategy, onCancel, onConfirm }: ConfirmLiveModalProps) {
  const [text, setText] = useState("");
  const unlocked = text.trim().toUpperCase() === "LIVE";

  return (
    <div className="modal-backdrop" onClick={onCancel}>
      <div className="modal-box" style={{ maxWidth: 460 }} onClick={(e) => e.stopPropagation()}>
        <div className="panel-head">
          <span>CONFIRM LIVE DEPLOYMENT</span>
        </div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div className="mono">
            Deploy <span className="amber">{strategy}</span> in{" "}
            <span className="neg">LIVE REAL-MONEY MODE</span> via DhanBroker?
          </div>
          <div className="muted mono" style={{ fontSize: "var(--fs-chrome)" }}>
            Ensure NSE_FNO contracts, static IP, &amp; Dhan credentials are valid. Type <b>LIVE</b>{" "}
            below to unlock.
          </div>
          <input
            className="input"
            placeholder="Type LIVE to confirm"
            value={text}
            onChange={(e) => setText(e.target.value)}
            autoFocus
          />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <button className="btn" onClick={onCancel}>
              CANCEL
            </button>
            <button
              className="btn btn-neg"
              disabled={!unlocked}
              onClick={() => {
                const txt = text.trim().toUpperCase();
                setText("");
                void onConfirm(txt);
              }}
            >
              CONFIRM DEPLOY LIVE
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
