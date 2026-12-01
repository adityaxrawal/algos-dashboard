import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { api } from "../../api/client";
import { v1 } from "../../api/v1";
import { useTerminalStore } from "../../store/terminalStore";
import type { ReconcileResultDTO } from "../../types/terminal";
import { fmtINR, fmtNum } from "../../utils/format";

const CHARGE_KEYS = ["brokerage", "stt", "transaction", "sebi", "ipft", "dp_charge", "gst", "stamp", "total"] as const;

/** Contract-note cost reconciliation: compare modelled charges with the numbers on a real contract note. */
export function ContractNotePanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const runsQ = useQuery({ queryKey: ["v1", "backtests", "names"], queryFn: () => v1.backtests({ limit: 50 }) });
  const backtestNames = runsQ.data?.items.map((r) => r.run_id) ?? [];
  const [reconcileRes, setReconcileRes] = useState<ReconcileResultDTO | null>(null);
  const [reconSource, setReconSource] = useState<"journal" | "backtest">("journal");
  const [reconRunId, setReconRunId] = useState("");
  const [charges, setCharges] = useState<{ key: string; value: string }[]>([
    { key: "stt", value: "" },
    { key: "total", value: "" },
  ]);
  const handleReconcile = async () => {
    try {
      const actual: Record<string, number> = {};
      for (const c of charges) {
        const v = Number(c.value);
        if (c.key.trim() && Number.isFinite(v)) actual[c.key.trim()] = v;
      }
      const res = await api.reconcileContractNote(reconSource, actual, reconSource === "backtest" && reconRunId ? reconRunId : undefined);
      setReconcileRes(res);
      showToast(`Reconciled ${reconSource} charges (diff ${fmtINR(res.total_diff_inr)})`, "info");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };
  return (
        <div className="panel panel--form">
      <div className="panel-head">
        <span>CONTRACT-NOTE RECONCILIATION</span>
        <button className="btn btn-xs btn-amber" onClick={handleReconcile}>
          <ShieldCheck size={10} /> RECONCILE
        </button>
      </div>
      <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {/* Source: journal CSV or a backtest run's trades CSV (POST /api/reports/reconcile) */}
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
          <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
            SOURCE
            <select
              className="select"
              value={reconSource}
              onChange={(e) => setReconSource(e.target.value as "journal" | "backtest")}
              style={{ display: "block" }}
            >
              <option value="journal">journal (fills.csv)</option>
              <option value="backtest">backtest run</option>
            </select>
          </label>
          {reconSource === "backtest" && (
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              RUN
              <select
                className="select"
                value={reconRunId}
                onChange={(e) => setReconRunId(e.target.value)}
                style={{ display: "block" }}
              >
                <option value="">SELECT RUN…</option>
                {backtestNames.map((n) => (
                  <option key={n} value={n}>{n}</option>
                ))}
              </select>
            </label>
          )}
        </div>

        {/* Arbitrary actual charge rows → `actual_charges` map */}
        <div>
          <div className="mono muted" style={{ fontSize: "var(--fs-micro)", marginBottom: 3 }}>ACTUAL CHARGES (INR)</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {charges.map((c, i) => (
              <div key={i} style={{ display: "flex", gap: 4 }}>
                <select
                  className="select"
                  value={c.key}
                  onChange={(e) => {
                    const next = [...charges];
                    next[i] = { ...next[i], key: e.target.value };
                    setCharges(next);
                  }}
                  style={{ width: 150 }}
                >
                  {[...new Set([c.key, ...CHARGE_KEYS])].map((k) => (
                    <option key={k} value={k}>{k}</option>
                  ))}
                </select>
                <input
                  className="input"
                  type="number"
                  placeholder="0"
                  value={c.value}
                  onChange={(e) => {
                    const next = [...charges];
                    next[i] = { ...next[i], value: e.target.value };
                    setCharges(next);
                  }}
                  style={{ flex: 1 }}
                />
                <button
                  className="btn btn-xs"
                  onClick={() => setCharges(charges.filter((_, j) => j !== i))}
                  title="Remove row"
                >
                  ✕
                </button>
              </div>
            ))}
            <button
              className="btn btn-xs"
              onClick={() => setCharges([...charges, { key: "brokerage", value: "" }])}
            >
              + ADD CHARGE
            </button>
          </div>
        </div>

        {reconcileRes && (
          <div className="mono" style={{ fontSize: "var(--fs-chrome)", display: "flex", flexDirection: "column", gap: 4 }}>
            <div>
              Modelled: <b>{fmtINR(reconcileRes.modelled_total_inr)}</b> · Actual:{" "}
              <b>{fmtINR(reconcileRes.actual_total_inr)}</b> · Diff:{" "}
              <span className={Math.abs(reconcileRes.total_diff_inr) > 5 ? "neg" : "pos"}>
                {fmtINR(reconcileRes.total_diff_inr)}
              </span>
            </div>
            {reconcileRes.line_items?.length > 0 && (
              <table className="term-table">
                <thead>
                  <tr>
                    <th>ITEM</th>
                    <th className="r">MODELLED</th>
                    <th className="r">ACTUAL</th>
                    <th className="r">DIFF</th>
                    <th className="r">DIFF %</th>
                  </tr>
                </thead>
                <tbody>
                  {reconcileRes.line_items.map((li, i) => (
                    <tr key={i}>
                      <td className="amber">{li.item}</td>
                      <td className="r">{fmtINR(li.modelled_inr)}</td>
                      <td className="r">{fmtINR(li.actual_inr)}</td>
                      <td className={`r ${li.diff_inr >= 0 ? "pos" : "neg"}`}>{fmtINR(li.diff_inr)}</td>
                      <td className="r">{fmtNum(li.diff_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
