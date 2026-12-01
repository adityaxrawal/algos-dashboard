import {
  Activity,
  Wallet,
  BarChart3,
  Cpu,
  Database,
  Search as SearchIcon,
  FileText,
  FlaskConical,
  Landmark,
  Layers,
  LayoutDashboard,
  Settings as SettingsIcon,
  Sigma,
} from "lucide-react";
import { useTerminalStore } from "../../store/terminalStore";
import type { WorkspaceId } from "../../types/terminal";

const NAV_ITEMS: { id: WorkspaceId; fkey: string; label: string; icon: typeof Layers }[] = [
  { id: "MONITOR", fkey: "`", label: "MONITOR", icon: LayoutDashboard },
  { id: "F1_FLEET", fkey: "F1", label: "FLEET", icon: Layers },
  { id: "F2_STRATEGY", fkey: "F2", label: "STRATEGY", icon: Cpu },
  { id: "F3_INSTRUMENTS", fkey: "F3", label: "INSTRUMENTS", icon: SearchIcon },
  { id: "F4_BACKTEST", fkey: "F4", label: "BACKTEST LAB", icon: FlaskConical },
  { id: "F5_BLOTTER", fkey: "F5", label: "BLOTTER & RISK", icon: BarChart3 },
  { id: "F6_DATA", fkey: "F6", label: "MARKET DATA", icon: Database },
  { id: "F7_LOGS", fkey: "F7", label: "LOGS & ALERTS", icon: FileText },
  { id: "F8_SETTINGS", fkey: "F8", label: "SETTINGS", icon: SettingsIcon },
  { id: "F9_BROKER", fkey: "F9", label: "BROKER", icon: Landmark },
  { id: "F10_SYSTEM", fkey: "F10", label: "SYSTEM", icon: Activity },
  { id: "F11_ACCOUNT", fkey: "F11", label: "ACCOUNT", icon: Wallet },
  { id: "F12_RESEARCH", fkey: "F12", label: "RESEARCH", icon: Sigma },
];

export function SideRail() {
  const { workspace, setWorkspace } = useTerminalStore();

  return (
    <aside className="term-rail">
      <div className="muted mono rail-label" style={{ padding: "4px 10px", fontSize: "var(--fs-micro)", letterSpacing: "0.08em" }}>
        WORKSPACES
      </div>
      {NAV_ITEMS.map((item) => {
        const Icon = item.icon;
        return (
          <button
            key={item.id}
            className={`rail-btn ${workspace === item.id ? "active" : ""}`}
            onClick={() => setWorkspace(item.id)}
            title={item.label}
          >
            <span className="rail-fkey">{item.fkey}</span>
            <Icon size={13} />
            <span className="rail-label">{item.label}</span>
          </button>
        );
      })}

    </aside>
  );
}
