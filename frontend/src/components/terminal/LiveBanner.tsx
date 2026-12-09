import { useDataSync } from "../../hooks/useDataSync";
import { usePortfolio } from "../../hooks/usePortfolio";
import { tokenBlocked } from "../../utils/dataSync";
import { useRiskHeadroom } from "../../hooks/useRiskHeadroom";
import { useTerminalStore } from "../../store/terminalStore";
import { Stat } from "../ui";

/** Red bar on EVERY screen while any live deployment is active, so live mode can never be mistaken for paper. */
export function LiveBanner() {
  const { portfolio } = usePortfolio();
  const { killEngaged, killReason } = useRiskHeadroom();
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const live = portfolio.live;
  const blocked = tokenBlocked(useDataSync().data);
  return (
    <>
      {blocked && (
        <div className="live-banner kill-banner" role="alert" data-testid="token-banner">
          <b>DHAN TOKEN REFUSED</b>
          <span>
            {[blocked.sync && "data sync", blocked.live && "live capture"].filter(Boolean).join(" and ")} waiting for a new token
            — it resumes by itself once one is saved
          </span>
          <button className="btn btn-xs btn-neg" onClick={() => setWorkspace("F9_BROKER")}>OPEN BROKER</button>
        </div>
      )}
      {killEngaged && (
        <div className="live-banner kill-banner" role="alert">
          <b>KILL SWITCH ENGAGED</b>
          <span>{killReason ?? "start/resume blocked"} — release on Blotter &amp; Risk</span>
          <button className="btn btn-xs btn-neg" onClick={() => setWorkspace("F5_BLOTTER")}>OPEN RISK</button>
        </div>
      )}
      {live.deployments > 0 && <LiveRow live={live} onOpen={() => setWorkspace("F1_FLEET")} />}
    </>
  );
}

function LiveRow({ live, onOpen }: { live: ReturnType<typeof usePortfolio>["portfolio"]["live"]; onOpen: () => void }) {
  return (
    <div className="live-banner" role="status">
      <span className="live-banner-dot" />
      <b>LIVE TRADING ACTIVE</b>
      <span>
        {live.deployments} deployment{live.deployments === 1 ? "" : "s"} · {live.openPositions} open position{live.openPositions === 1 ? "" : "s"} · P&L today{" "}
        {live.loaded ? <Stat value={live.todayTotal} signed inr dp={0} /> : "…"}
      </span>
      <button className="btn btn-xs btn-neg" onClick={onOpen}>OPEN FLEET</button>
    </div>
  );
}
