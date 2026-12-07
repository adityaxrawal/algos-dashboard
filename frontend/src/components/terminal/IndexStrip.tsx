import { formatError } from "../../api/errors";
import { useIndices } from "../../hooks/useIndices";
import { useNow } from "../../hooks/useNow";
import { fmtAge } from "../../utils/timeFormat";
import { fmtDec } from "../../utils/decimalFormat";
import { toneOf } from "../ui";

const TONE_ARROW: Record<string, string> = { pos: "▲", neg: "▼" };
const TONE_CLS: Record<string, string> = { pos: "pos", neg: "neg" };

type IndexQuoteItem = NonNullable<ReturnType<typeof useIndices>["data"]>["items"][number];

function IndexItem({ item }: { item: IndexQuoteItem }) {
  const tone = toneOf(item.change);
  const arrow = TONE_ARROW[tone] ?? "";
  const cls = TONE_CLS[tone] ?? "muted";
  // VIX is a level, not a price index: show change but never colour it as P&L-good/bad semantics differently — keep sign colours.
  return (
    <span className="idx-item" title={`${item.name} · prev close ${fmtDec(item.prev_close)}`}>
      <span className="idx-sym">{item.symbol === "INDIAVIX" ? "INDIA VIX" : item.symbol}</span>
      <span className="idx-px">{fmtDec(item.ltp)}</span>
      <span className={cls}>
        {arrow} {fmtDec(item.change, { sign: true })} ({fmtDec(item.change_pct, { sign: true })}%)
      </span>
    </span>
  );
}

function IndexPlaceholder({ isError, error }: { isError: boolean; error: unknown }) {
  if (isError) {
    return (
      <div className="index-strip" role="status" title={formatError(error)}>
        <span className="muted">INDEX FEED UNAVAILABLE · RETRYING</span>
      </div>
    );
  }
  return <div className="index-strip" aria-busy="true"><span className="muted">INDEX FEED…</span></div>;
}

function IndexRowList({ items, asOf, stale }: { items: IndexQuoteItem[]; asOf: string; stale: boolean }) {
  const prefix = stale ? "STALE · " : "";
  return (
    <div className={stale ? "index-strip index-stale" : "index-strip"} aria-label="Index prices">
      {items.map((item) => <IndexItem key={item.symbol} item={item} />)}
      <span className="idx-age muted">{prefix}DHAN · {fmtAge(asOf)} ago</span>
    </div>
  );
}

/** Thin ticker row under the top bar: NIFTY / BANKNIFTY / INDIA VIX from Dhan (MKT-01). Hidden without broker credentials. */
export function IndexStrip() {
  const q = useIndices();
  useNow(5000); // keeps the age label honest
  // No broker credentials: the strip is intentionally absent (stable for the whole session).
  if (q.unavailable) return null;
  // Every other state renders a strip of the SAME height, so the chrome — and everything under it — never shifts
  // when the first response lands, a poll fails, or the feed recovers.
  if (!q.data) return <IndexPlaceholder isError={q.isError} error={q.error} />;
  return <IndexRowList items={q.data.items} asOf={q.data.as_of} stale={q.isError} />;
}
