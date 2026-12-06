import { useEffect } from "react";
import { useTerminalStore } from "../../store/terminalStore";
import { WORKSPACES } from "../../workspaces";

export function HelpOverlay() {
  const { helpOpen, setHelpOpen } = useTerminalStore();
  useEffect(() => {
    if (!helpOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setHelpOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [helpOpen, setHelpOpen]);
  if (!helpOpen) return null;
  return (
    <div className="modal-backdrop" role="presentation" onClick={() => setHelpOpen(false)}>
      <div className="modal-box u-mw-560px" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { if (e.key === "Escape") setHelpOpen(false); }}>
        <div className="panel-head"><span>KEYBOARD SHORTCUTS</span><button className="btn btn-xs" onClick={() => setHelpOpen(false)}>ESC</button></div>
        <div className="panel-body stack-sm">
          <div className="help-grid">
            {WORKSPACES.map((w) => (
              <div key={w.id} className="help-row"><kbd>{w.fkey}</kbd><span>{w.label}</span></div>
            ))}
          </div>
          <div className="help-grid">
            <div className="help-row"><kbd>⌘K</kbd><span>Go to / command palette (also <kbd>/</kbd>)</span></div>
            <div className="help-row"><kbd>?</kbd><span>This help</span></div>
            <div className="help-row"><kbd>1…9</kbd><span>Switch sub-tab on the current screen</span></div>
            <div className="help-row"><kbd>Esc</kbd><span>Close dialogs</span></div>
          </div>
        </div>
      </div>
    </div>
  );
}
