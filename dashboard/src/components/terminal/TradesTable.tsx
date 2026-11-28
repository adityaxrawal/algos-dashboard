import { fmtINR, fmtNum } from "../../utils/format";
import { TableHead, type TableColumn } from "./TablePanel";

interface TradesTableProps {
  trades: Record<string, unknown>[];
  showStrategyMode?: boolean;
  showTs?: boolean;
  showReason?: boolean;
  emptyText?: string;
}

export function TradesTable({
  trades,
  showStrategyMode = false,
  showTs = false,
  showReason = false,
  emptyText = "NO TRADES",
}: TradesTableProps) {
  const columns: TableColumn[] = [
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
            const rawTs = String(t.exit_ts || t.ts || t.entry_ts || "");
            const shortTs = rawTs.length >= 19 ? rawTs.slice(0, 19).replace("T", " ") : rawTs || "—";
            return (
              <tr key={i}>
                {showTs && <td className="muted">{shortTs}</td>}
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
                <td className="r">{fmtNum(t.entry_price != null ? Number(t.entry_price) : null)}</td>
                <td className="r">{fmtNum(t.exit_price != null ? Number(t.exit_price) : null)}</td>
                <td className={`r ${net == null ? "muted" : net >= 0 ? "pos" : "neg"}`}>{fmtINR(net)}</td>
                {showReason && <td className="muted">{String(t.reason || "")}</td>}
              </tr>
            );
          })
        )}
      </tbody>
    </>
  );
}
