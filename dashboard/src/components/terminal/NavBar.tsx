import { useEffect } from "react";
import { fkeyOf, modeOf } from "../../nav";
import { MODES, SCREEN_LABEL } from "../../navConfig";
import { useTerminalStore } from "../../store/terminalStore";
import { SubTabs } from "../ui";
import { WORKSPACES } from "../../workspaces";

/** Mode tabs (MONITOR · BUILD · DATA · SYSTEM) + numbered screens of the current mode. Digits 1..n switch screen. */
export function NavBar() {
  const workspace = useTerminalStore((s) => s.workspace);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const mode = modeOf(workspace);

  useEffect(() => {
    const label = WORKSPACES.find((w) => w.id === workspace)?.label ?? "";
    document.title = `${SCREEN_LABEL[workspace] ?? label} · ALGOD`;
  }, [workspace]);

  return (
    <nav className="navbar" aria-label="Primary">
      <div className="mode-tabs" role="tablist" aria-label="Sections">
        {MODES.map((m) => (
          <button
            key={m.id}
            role="tab"
            aria-selected={m.id === mode.id}
            className={`mode-tab${m.id === mode.id ? " active" : ""}`}
            onClick={() => m.id !== mode.id && setWorkspace(m.screens[0])}
          >
            {m.label}
          </button>
        ))}
      </div>
      <SubTabs
        tabs={mode.screens.map((id) => ({ id, label: SCREEN_LABEL[id], hint: fkeyOf(id) }))}
        active={workspace}
        onChange={setWorkspace}
      />
    </nav>
  );
}
