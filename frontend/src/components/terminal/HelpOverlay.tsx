import { useTerminalStore } from "../../store/terminalStore";
import { WORKSPACES } from "../../workspaces";
import { ModalDialog } from "../ui/ModalDialog";

export function HelpOverlay() {
  const { helpOpen, setHelpOpen } = useTerminalStore();
  if (!helpOpen) return null;
  return (
    <ModalDialog ariaLabel="Keyboard shortcuts" onClose={() => setHelpOpen(false)} className="u-mw-560px">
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
    </ModalDialog>
  );
}
