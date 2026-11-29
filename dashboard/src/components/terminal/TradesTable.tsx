import { fmtINR, fmtNum, fmtPct } from "../../utils/format";
import { TableHead, type TableColumn } from "./TablePanel";

interface TradesTableProps {
  trades: Record<string, unknown>[];
  showStrategyMode?: boolean;
  showTs?: boolean;
  showReason?: boolean;
  detailed?: boolean;
  emptyText?: string;
}

function fmtShortTs(raw: unknown): string {
  const s = String(raw || "");
  if (!s) return "—";
  return s.length >= 19 ? s.slice(0, 19).replace("T", " ") : s;
}

function fmtHoldDuration(entryRaw: unknown, exitRaw: unknown): string {
  if (!entryRaw || !exitRaw) return "—";
  const t0 = Date.parse(String(entryRaw));
  const t1 = Date.parse(String(exitRaw));
  if (!Number.isFinite(t0) || !Number.isFinite(t1) || t1 < t0) return "—";
  const mins = Math.round((t1 - t0) / 60_000);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  if (hrs < 24) return rem ? `${hrs}h ${rem}m` : `${hrs}h`;
  const days = Math.floor(hrs / 24);
  const remH = hrs % 24;
  return remH ? `${days}d ${remH}h` : `${days}d`;
}

export function TradesTable({
  trades,
  showStrategyMode = false,
  showTs = false,
  showReason = false,
  detailed = false,
  emptyText = "NO TRADES",
}: TradesTableProps) {
  const columns: TableColumn[] = detailed
    ? [
        "ENTRY TS",
        "EXIT TS",
        "HOLD",
        ...(showStrategyMode ? ["STRAT", "MODE"] : []),
        "SYMBOL",
        "SIDE",
        { label: "QTY", align: "r" },
        { label: "ENTRY", align: "r" },
        { label: "EXIT", align: "r" },
        { label: "GROSS P&L", align: "r" },
        { label: "COSTS", align: "r" },
        { label: "NET P&L", align: "r" },
        { label: "RET %", align: "r" },
        "TAG",
        ...(showReason ? ["REASON"] : []),
      ]
    : [
        ...(showTs ? ["TS"] : []),
        ...(showStrategyMode ? ["STRAT", "MODE"] : []),
        "SYMBOL",
        "SIDE",
        { label: "QTY", align: "r" },
        { label: "ENTRY", align: "r" },
        { label: "EXIT", align: "r" },
        { label: "NET P&L", align: "r" },
        ...(showReason ? ["REASON"] : []),
      ];

  return (
    <>
      <TableHead columns={columns} />
      <tbody>
        {trades.length === 0 ? (
          <tr>
            <td colSpan={columns.length} className="c muted">{emptyText}</td>
          </tr>
        ) : (
          trades.map((t, i) => {
            const net = t.net_pnl != null ? Number(t.net_pnl) : null;
            const gross = t.gross_pnl != null ? Number(t.gross_pnl) : null;
            const costs = t.costs != null ? Number(t.costs) : null;
            const qty = t.quantity != null ? Number(t.quantity) : null;
            const entryPx = t.entry_price != null ? Number(t.entry_price) : null;
            const exitPx = t.exit_price != null ? Number(t.exit_price) : null;
            const notional = entryPx && qty ? Math.abs(entryPx * qty) : 0;
            const retPct = net != null && notional > 0 ? (net / notional) * 100 : null;
            const shortTs = fmtShortTs(t.exit_ts || t.ts || t.entry_ts);
            return (
              <tr key={i}>
                {detailed ? (
                  <>
                    <td className="muted">{fmtShortTs(t.entry_ts)}</td>
                    <td className="muted">{fmtShortTs(t.exit_ts)}</td>
                    <td className="muted">{fmtHoldDuration(t.entry_ts, t.exit_ts)}</td>
                  </>
                ) : (
                  showTs && <td className="muted">{shortTs}</td>
                )}
                {showStrategyMode && (
                  <>
                    <td className="amber">{String(t.strategy || "")}</td>
                    <td>
                      <span className={`badge ${t.mode === "live" ? "badge-live" : "badge-paper"}`}>
                        {String(t.mode || "")}
                      </span>
                    </td>
                  </>
                )}
                <td className={showReason ? "amber" : undefined}>{String(t.symbol || "")}</td>
                <td className={t.side === "BUY" ? "pos" : "neg"}>{String(t.side || "")}</td>
                <td className="r">{String(t.quantity || "")}</td>
                <td className="r">{fmtNum(entryPx)}</td>
                <td className="r">{fmtNum(exitPx)}</td>
                {detailed && (
                  <>
                    <td className={`r ${gross == null ? "muted" : gross >= 0 ? "pos" : "neg"}`}>{fmtINR(gross)}</td>
                    <td className="r muted">{fmtINR(costs)}</td>
                  </>
                )}
                <td className={`r ${net == null ? "muted" : net >= 0 ? "pos" : "neg"}`}>{fmtINR(net)}</td>
                {detailed && (
                  <>
                    <td className={`r ${retPct == null ? "muted" : retPct >= 0 ? "pos" : "neg"}`}>{fmtPct(retPct)}</td>
                    <td className="muted">{String(t.tag || "—")}</td>
                  </>
                )}
                {showReason && <td className="muted">{String(t.reason || "")}</td>}
              </tr>
            );
          })
        )}
      </tbody>
    </>
  );
}
