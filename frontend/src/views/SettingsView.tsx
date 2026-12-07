import { HCell, HGrid } from "../components/ui";
import { AdvancedTab } from "./settings/AdvancedTab";
import { AlertsTab } from "./settings/AlertsTab";
import { CalendarTab } from "./settings/CalendarTab";
import { CostModelTab } from "./settings/CostModelTab";
import { DefaultsTab } from "./settings/DefaultsTab";
import { EventsPanel } from "./settings/EventsPanel";
import { FnoTab } from "./settings/FnoTab";

/**
 * Settings (F8) — DASHBOARD_SPEC §13 and §11. One hierarchical grid instead of six tabs:
 * row 1 = defaults + calendar beside email alerts; row 2 = the tall cost-model tables beside a stack of
 * F&O defaults, contract notes and the audit log.
 */
export function SettingsView() {
  return (
    <HGrid data-testid="settings-grid">
      <HCell span={7}>
        <DefaultsTab />
        <CalendarTab />
        <EventsPanel />
      </HCell>
      <HCell span={5}><AlertsTab /></HCell>
      <HCell span={5}><CostModelTab /></HCell>
      <HCell span={7}>
        <FnoTab />
        <AdvancedTab />
      </HCell>
    </HGrid>
  );
}
