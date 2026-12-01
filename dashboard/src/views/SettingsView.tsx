import { useUrlState } from "../hooks/useUrlState";
import { AdvancedTab } from "./settings/AdvancedTab";
import { AlertsTab } from "./settings/AlertsTab";
import { CalendarTab } from "./settings/CalendarTab";
import { CostModelTab } from "./settings/CostModelTab";
import { DefaultsTab } from "./settings/DefaultsTab";
import { FnoTab } from "./settings/FnoTab";

/** Settings (F8) — DASHBOARD_SPEC §13 and §11: Defaults · Cost model · Calendar · Alerts · F&O · Advanced. */
const TABS = ["defaults", "cost-model", "calendar", "alerts", "fno", "advanced"] as const;
type Tab = (typeof TABS)[number];

export function SettingsView() {
  const [raw, setTab] = useUrlState("tab", "defaults");
  const tab: Tab = (TABS as readonly string[]).includes(raw) ? (raw as Tab) : "defaults";
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="panel">
        <div className="panel-head">
          <span>SETTINGS</span>
          <div style={{ display: "flex", gap: 4 }}>
            {TABS.map((t) => <button key={t} className={`btn btn-xs ${tab === t ? "btn-amber" : ""}`} onClick={() => setTab(t)}>{t.replace("-", " ").toUpperCase()}</button>)}
          </div>
        </div>
      </div>
      {tab === "defaults" && <DefaultsTab />}
      {tab === "cost-model" && <CostModelTab />}
      {tab === "calendar" && <CalendarTab />}
      {tab === "alerts" && <AlertsTab />}
      {tab === "fno" && <FnoTab />}
      {tab === "advanced" && <AdvancedTab />}
    </div>
  );
}
