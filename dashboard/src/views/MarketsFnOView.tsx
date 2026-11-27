import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api } from "../api/client";
import { useTerminalStore } from "../store/terminalStore";
import type { MarketQuote, OptionChainResponse } from "../types/terminal";
import { fmtNum, fmtPct } from "../utils/format";

export function MarketsFnOView() {
  const { quotes, setQuotes } = useTerminalStore();
  const [customSyms, setCustomSyms] = useState("");
  const [selectedQuote, setSelectedQuote] = useState<MarketQuote | null>(null);
  const [underlying, setUnderlying] = useState("NIFTY");
  const [expiry, setExpiry] = useState<string | undefined>(undefined);
  const [chain, setChain] = useState<OptionChainResponse | null>(null);
  const [loadingQuotes, setLoadingQuotes] = useState(false);
  const [loadingChain, setLoadingChain] = useState(false);

  const loadQuotes = async () => {
    setLoadingQuotes(true);
    try {
      const syms = customSyms
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await api.dhanQuotes(syms.length ? syms : undefined);
      setQuotes(res.quotes || []);
      if (!selectedQuote && res.quotes?.length) setSelectedQuote(res.quotes[0]);
    } catch {
      // handled gracefully
    } finally {
      setLoadingQuotes(false);
    }
  };

  const loadChain = async (und = underlying, exp = expiry) => {
    setLoadingChain(true);
    try {
      const res = await api.dhanOptionChain(und, exp, 10);
      setChain(res);
      if (!exp && res.selected_expiry) setExpiry(res.selected_expiry);
    } catch {
      // handled gracefully
    } finally {
      setLoadingChain(false);
    }
  };

  useEffect(() => {
    loadQuotes();
    loadChain(underlying, undefined);
    const id = window.setInterval(() => {
      loadQuotes();
    }, 4000);
    return () => window.clearInterval(id);
  }, []);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {/* Watchlist + 5-Level Market Depth */}
      <div className="grid-asymmetric">
        <div className="panel">
          <div className="panel-head">
            <span>DHAN MARKET WATCHLIST (IDX_I / NSE_EQ / NSE_FNO)</span>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <input
                className="input"
                placeholder="Add symbols (e.g. NIFTY,TCS)"
                value={customSyms}
                onChange={(e) => setCustomSyms(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && loadQuotes()}
                style={{ width: 190 }}
              />
              <button className="btn btn-xs" onClick={loadQuotes} disabled={loadingQuotes}>
                <RefreshCw size={10} /> POLL
              </button>
            </div>
          </div>
          <div className="table-wrap" style={{ maxHeight: 280 }}>
            <table className="term-table">
              <thead>
                <tr>
                  <th>SYMBOL</th>
                  <th>SEG</th>
                  <th className="r">LTP</th>
                  <th className="r">CHG %</th>
                  <th className="r">BID</th>
                  <th className="r">ASK</th>
                  <th className="r">VOL</th>
                  <th className="r">OI</th>
                  <th className="r">DAY H/L</th>
                </tr>
              </thead>
              <tbody>
                {quotes.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="c muted">
                      NO LIVE QUOTES — CHECK DHAN CREDENTIALS OR MARKET HOURS
                    </td>
                  </tr>
                ) : (
                  quotes.map((q) => {
                    const active = selectedQuote?.security_id === q.security_id;
                    return (
                      <tr
                        key={`${q.segment}:${q.security_id}`}
                        onClick={() => setSelectedQuote(q)}
                        style={{
                          cursor: "pointer",
                          background: active ? "var(--amber-dim)" : undefined,
                        }}
                      >
                        <td className="amber">{q.symbol}</td>
                        <td className="muted">{q.segment}</td>
                        <td className="r">{fmtNum(q.ltp)}</td>
                        <td className={`r ${(q.change_pct ?? 0) >= 0 ? "pos" : "neg"}`}>
                          {fmtPct(q.change_pct)}
                        </td>
                        <td className="r pos">{fmtNum(q.best_bid)}</td>
                        <td className="r neg">{fmtNum(q.best_ask)}</td>
                        <td className="r">{q.volume ? q.volume.toLocaleString("en-IN") : "—"}</td>
                        <td className="r">{q.oi ? q.oi.toLocaleString("en-IN") : "—"}</td>
                        <td className="r muted">
                          {fmtNum(q.high)} / {fmtNum(q.low)}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* 5-Level Market Depth */}
        <div className="panel">
          <div className="panel-head">
            <span>5-LEVEL DEPTH — {selectedQuote?.symbol || "SELECT SYMBOL"}</span>
            <span className="cyan">{selectedQuote ? `LTP ${fmtNum(selectedQuote.ltp)}` : ""}</span>
          </div>
          <div className="panel-body">
            {!selectedQuote ? (
              <div className="mono muted">Click any watchlist row to inspect 5-level depth.</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div className="grid-2">
                  <table className="term-table">
                    <thead>
                      <tr>
                        <th className="r">BID QTY</th>
                        <th className="r">BID PX</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(selectedQuote.depth?.buy || []).map((lvl, i) => (
                        <tr key={i}>
                          <td className="r">{lvl.quantity}</td>
                          <td className="r pos">{fmtNum(lvl.price)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <table className="term-table">
                    <thead>
                      <tr>
                        <th>ASK PX</th>
                        <th className="r">ASK QTY</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(selectedQuote.depth?.sell || []).map((lvl, i) => (
                        <tr key={i}>
                          <td className="neg">{fmtNum(lvl.price)}</td>
                          <td className="r">{lvl.quantity}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="mono muted" style={{ fontSize: 10, display: "flex", justifyContent: "space-between" }}>
                  <span>UC: {fmtNum(selectedQuote.upper_circuit)}</span>
                  <span>LC: {fmtNum(selectedQuote.lower_circuit)}</span>
                  <span>PREV: {fmtNum(selectedQuote.prev_close)}</span>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* F&O Option Chain Desk */}
      <div className="panel">
        <div className="panel-head">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span>F&amp;O OPTION CHAIN DESK</span>
            <select
              className="select"
              value={underlying}
              onChange={(e) => {
                const u = e.target.value;
                setUnderlying(u);
                setExpiry(undefined);
                loadChain(u, undefined);
              }}
            >
              <option value="NIFTY">NIFTY</option>
              <option value="BANKNIFTY">BANKNIFTY</option>
              <option value="FINNIFTY">FINNIFTY</option>
              <option value="RELIANCE">RELIANCE</option>
              <option value="HDFCBANK">HDFCBANK</option>
            </select>
            {chain?.expiries && chain.expiries.length > 0 && (
              <select
                className="select"
                value={chain.selected_expiry}
                onChange={(e) => {
                  setExpiry(e.target.value);
                  loadChain(underlying, e.target.value);
                }}
              >
                {chain.expiries.map((ex) => (
                  <option key={ex} value={ex}>{ex}</option>
                ))}
              </select>
            )}
            <button
              className="btn btn-xs"
              onClick={() => loadChain(underlying, chain?.selected_expiry)}
              disabled={loadingChain}
            >
              <RefreshCw size={10} /> REFRESH CHAIN
            </button>
          </div>
          <div style={{ display: "flex", gap: 12, fontSize: 11 }}>
            <span>SPOT: <span className="cyan">{fmtNum(chain?.spot_ltp)}</span></span>
            <span>ATM: <span className="amber">{chain?.atm_strike || "—"}</span></span>
            <span>PCR: <span className="pos">{chain?.pcr ?? "—"}</span></span>
            <span>MAX PAIN: <span className="amber">{chain?.max_pain ?? "—"}</span></span>
          </div>
        </div>

        {chain?.error ? (
          <div className="panel-body mono neg">{chain.error}</div>
        ) : (
          <div className="table-wrap" style={{ maxHeight: 380 }}>
            <table className="term-table">
              <thead>
                <tr>
                  <th className="r">CE OI</th>
                  <th className="r">CE VOL</th>
                  <th className="r">CE BID/ASK</th>
                  <th className="r">CE LTP</th>
                  <th className="c">STRIKE</th>
                  <th className="r">PE LTP</th>
                  <th className="r">PE BID/ASK</th>
                  <th className="r">PE VOL</th>
                  <th className="r">PE OI</th>
                </tr>
              </thead>
              <tbody>
                {(chain?.strikes || []).map((row) => {
                  const isAtm = row.strike === chain?.atm_strike;
                  return (
                    <tr
                      key={row.strike}
                      style={{ background: isAtm ? "var(--amber-dim)" : undefined }}
                    >
                      <td className="r">{row.ce?.oi ? row.ce.oi.toLocaleString("en-IN") : "—"}</td>
                      <td className="r muted">{row.ce?.volume ? row.ce.volume.toLocaleString("en-IN") : "—"}</td>
                      <td className="r muted">{fmtNum(row.ce?.bid)} / {fmtNum(row.ce?.ask)}</td>
                      <td className="r pos">{fmtNum(row.ce?.ltp)}</td>
                      <td className="c amber" style={{ fontWeight: 700, background: "var(--bg-elevated)" }}>
                        {row.strike}
                      </td>
                      <td className="r neg">{fmtNum(row.pe?.ltp)}</td>
                      <td className="r muted">{fmtNum(row.pe?.bid)} / {fmtNum(row.pe?.ask)}</td>
                      <td className="r muted">{row.pe?.volume ? row.pe.volume.toLocaleString("en-IN") : "—"}</td>
                      <td className="r">{row.pe?.oi ? row.pe.oi.toLocaleString("en-IN") : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
