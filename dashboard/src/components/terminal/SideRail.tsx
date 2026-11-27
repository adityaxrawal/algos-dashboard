import {
  Activity,
  BarChart3,
  Cpu,
  Database,
  FileText,
  FlaskConical,
  Layers,
} from "lucide-react";
import { useTerminalStore } from "../../store/terminalStore";
import type { WorkspaceId } from "../../types/terminal";

const NAV_ITEMS: { id: WorkspaceId; fkey: string; label: string; icon: typeof Layers }[] = [
  { id: "F1_FLEET", fkey: "F1", label: "FLEET", icon: Layers },
  { id: "F2_STRATEGY", fkey: "F2", label: "STRATEGY", icon: Cpu },
  { id: "F3_MARKETS", fkey: "F3", label: "MARKETS", icon: Activity },
  { id: "F4_BACKTEST", fkey: "F4", label: "BACKTEST LAB", icon: FlaskConical },
  { id: "F5_BLOTTER", fkey: "F5", label: "BLOTTER & RISK", icon: BarChart3 },
  { id: "F6_DATA", fkey: "F6", label: "DATA PIPELINE", icon: Database },
  { id: "F7_LOGS", fkey: "F7", label: "LOGS & ALERTS", icon: FileText },
];

export function SideRail() {
  const { workspace, setWorkspace, deployments, selectedStrategy, setSelectedStrategy } =
    useTerminalStore();

  const strategies = Array.from(new Set(deployments.map((d) => d.strategy)));

  return (
    <aside className="term-rail">
      <div className="muted mono" style={{ padding: "4px 10px", fontSize: 10, letterSpacing: "0.08em" }}>
        WORKSPACES
      </div>
      {NAV_ITEMS.map((item) => {
        const Icon = item.icon;
        return (
          <button
            key={item.id}
            className={`rail-btn ${workspace === item.id ? "active" : ""}`}
            onClick={() => setWorkspace(item.id)}
          >
            <span className="rail-fkey">{item.fkey}</span>
            <Icon size={13} />
            <span>{item.label}</span>
          </button>
        );
      })}

      <div
        className="muted mono"
        style={{ padding: "12px 10px 4px", fontSize: 10, letterSpacing: "0.08em", borderTop: "1px solid var(--border)", marginTop: 8 }}
      >
        STRATEGIES
      </div>
      {(strategies.length ? strategies : ["s1-orb", "s2-vwap", "s3-momentum", "s4-gap", "s5-squeeze"]).map((s) => {
        const paper = deployments.find((d) => d.strategy === s && d.mode === "paper");
        const live = deployments.find((d) => d.strategy === s && d.mode === "live");
        const active = workspace === "F2_STRATEGY" && selectedStrategy === s;
        return (
          <button
            key={s}
            className={`rail-btn ${active ? "active" : ""}`}
            onClick={() => {
              setSelectedStrategy(s);
              setWorkspace("F2_STRATEGY");
            }}
            style={{ justifyContent: "space-between" }}
          >
            <span>{s}</span>
            <span style={{ display: "flex", gap: 3 }}>
              <span
                title="Paper status"
                style={{
                  width: 6,
                  height: 6,
                  borderRadius: "50%",
                  background: paper?.is_running ? "var(--violet)" : "var(--border-bright)",
                }}
              />
              <span
                title="Live status"
                style={{
                  width: 6,
                  height: 6,
                  borderRadius: "50%",
                  background: live?.is_running ? "var(--amber)" : "var(--border-bright)",
                }}
              />
            </span>
          </button>
        );
      })}
    </aside>
  );
}
