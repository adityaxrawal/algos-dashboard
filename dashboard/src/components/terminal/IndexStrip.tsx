import { useIndices } from "../../hooks/useIndices";
import { useNow } from "../../hooks/useNow";
import { fmtAge } from "../../utils/format";
import { fmtDec } from "../../utils/decimal";
import { toneOf } from "../ui";

/** Thin ticker row under the top bar: NIFTY / BANKNIFTY / INDIA VIX from Dhan (MKT-01). Hidden without broker credentials. */
export function IndexStrip() {
  const q = useIndices();
  useNow(5000); // keeps the age label honest
  if (q.unavailable || (q.isPending && !q.data)) return null;
  if (q.isError && !q.data) {
    return <div className="index-strip"><span className="muted">INDEX FEED UNAVAILABLE</span></div>;
  }
  const d = q.data!;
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
