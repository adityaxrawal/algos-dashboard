import { HCell, HGrid } from "../components/ui";
import { ConnectionStatusCard, CredentialsCard, PreflightCard, StaticIpCard } from "./broker/BrokerCards";
import { ReconciliationPanel } from "./broker/ReconciliationPanel";

/**
 * Broker connection (DASHBOARD_SPEC page 1): token status/expiry, renewal,
 * static-IP whitelist, API health, pre-flight. Credentials are write-only —
 * values are never read back, rendered or logged.
 */
export function BrokerView() {
  return (
    <HGrid>
      <HCell span={12}><ReconciliationPanel /></HCell>
      <ConnectionStatusCard />
      <PreflightCard />
      <CredentialsCard />
      <StaticIpCard />
    </HGrid>
  );
}
