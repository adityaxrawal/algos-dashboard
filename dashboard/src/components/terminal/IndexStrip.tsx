import { formatError } from "../../api/client";
import { useIndices } from "../../hooks/useIndices";
import { useNow } from "../../hooks/useNow";
import { fmtAge } from "../../utils/format";
import { fmtDec } from "../../utils/decimal";
import { toneOf } from "../ui";

/** Thin ticker row under the top bar: NIFTY / BANKNIFTY / INDIA VIX from Dhan (MKT-01). Hidden without broker credentials. */
export function IndexStrip() {
  const q = useIndices();
  useNow(5000); // keeps the age label honest
  // No broker credentials: the strip is intentionally absent (stable for the whole session).
  if (q.unavailable) return null;
  // Every other state renders a strip of the SAME height, so the chrome — and everything under it — never shifts
  // when the first response lands, a poll fails, or the feed recovers.
  if (!q.data) {
    if (q.isError) {
      return (
        <div className="index-strip" role="status" title={formatError(q.error)}>
          <span className="muted">INDEX FEED UNAVAILABLE · RETRYING</span>
        </div>
      );
    }
    return <div className="index-strip" aria-busy="true"><span className="muted">INDEX FEED…</span></div>;
  }
  const d = q.data;
  const stale = q.isError; // we still show the last good values, flagged
  return (
    <div className={`index-strip${stale ? " index-stale" : ""}`} aria-label="Index prices">
      {d.items.map((i) => {
        const tone = toneOf(i.change);
        const arrow = tone === "pos" ? "▲" : tone === "neg" ? "▼" : "";
        // VIX is a level, not a price index: show change but never colour it as P&L-good/bad semantics differently — keep sign colours.
        return (
          <span key={i.symbol} className="idx-item" title={`${i.name} · prev close ${fmtDec(i.prev_close)}`}>
            <span className="idx-sym">{i.symbol === "INDIAVIX" ? "INDIA VIX" : i.symbol}</span>
            <span className="idx-px">{fmtDec(i.ltp)}</span>
            <span className={tone === "pos" ? "pos" : tone === "neg" ? "neg" : "muted"}>
              {arrow} {fmtDec(i.change, { sign: true })} ({fmtDec(i.change_pct, { sign: true })}%)
            </span>
          </span>
        );
      })}
      <span className="idx-age muted">{stale ? "STALE · " : ""}DHAN · {fmtAge(d.as_of)} ago</span>
    </div>
  );
}
