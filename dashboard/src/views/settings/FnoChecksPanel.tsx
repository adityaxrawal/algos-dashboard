import { useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge } from "../../components/ui";
import { CHECK_WORD, checkTone, spreadAge, spreadRows } from "../../utils/fnoChecks";

type FnoChecksData = Awaited<ReturnType<typeof v1.fnoChecks>>;
type FnoCheckItem = FnoChecksData["checks"][number];
type OptionSpreadsData = FnoChecksData["option_spreads"];

function FnoCheckCard({ c }: { c: FnoCheckItem }) {
  return (
    <div className="stack-sm" data-testid={`check-${c.id}`} data-status={c.status}>
      <div className="u-d-flex u-gap-8px u-ai-center">
        <Badge tone={checkTone(c.status)}>{CHECK_WORD[c.status]}</Badge>
        <span className="mono fs-chrome">{c.label}</span>
        <span className="mono muted fs-micro">{c.date ? `run ${c.date}` : ""}</span>
      </div>
      {c.facts.map((f) => <div key={f} className="mono muted fs-micro">{f}</div>)}
      {c.problems.map((p) => (
        <div key={p.scope + p.what} className="mono fs-micro">
          <span className={c.status === "fail" ? "neg" : "amber"}>{p.scope}: {p.count} {p.what}</span>
          <span className="muted"> — e.g. {p.sample.join(", ")}{p.count > p.sample.length ? ", …" : ""}</span>
        </div>
      ))}
      {c.note && <div className="mono muted fs-micro">{c.note}</div>}
    </div>
  );
}

function UnmeasuredSpreads({ note }: { note: string }) {
  return (
    <div className="stack-sm" data-testid="check-spreads">
      <div className="u-d-flex u-gap-8px u-ai-center">
        <Badge tone="muted">NOT MEASURED</Badge>
        <span className="mono fs-chrome">Option bid-ask spread (ticks, by strike distance)</span>
      </div>
      <div className="mono muted fs-micro">{note}</div>
      <div className="mono muted fs-micro">Run in market hours: <code>algod option-spreads</code> (the chain has no bid/ask otherwise).</div>
    </div>
  );
}

function MeasuredSpreads({ sp }: { sp: Extract<OptionSpreadsData, { found: true }> }) {
  const age = spreadAge(sp.age_days);
  return (
    <div className="stack-sm" data-testid="check-spreads">
      <div className="u-d-flex u-gap-8px u-ai-center">
        <Badge tone={age.stale ? "amber" : "pos"}>MEASURED</Badge>
        <span className="mono fs-chrome">Option bid-ask spread (ticks, by strike distance)</span>
        <span className="mono muted fs-micro">{sp.date} · {age.text} · {sp.quotes} quotes</span>
      </div>
      {age.stale && <div className="mono amber fs-micro">Older than 30 days — re-measure before using it as the option spread cost.</div>}
      {Object.entries(sp.underlyings).map(([u, by]) => (
        <table key={u} className="term-table">
          <thead><tr><th>{u}</th><th>MEDIAN</th><th>P75</th><th>MAX</th><th>QUOTES</th></tr></thead>
          <tbody>{spreadRows(by).map(({ label, b }) => (
            <tr key={label}><td className="mono">{label}</td><td className="mono r">{b.median_ticks}</td><td className="mono r">{b.p75_ticks}</td><td className="mono r">{b.max_ticks}</td><td className="mono r muted">{b.n}</td></tr>
          ))}</tbody>
        </table>
      ))}
      <div className="mono muted fs-micro">Run in market hours: <code>algod option-spreads</code> (the chain has no bid/ask otherwise).</div>
    </div>
  );
}

function OptionSpreadsSection({ sp }: { sp: OptionSpreadsData | undefined }) {
  if (!sp) return null;
  return sp.found ? <MeasuredSpreads sp={sp} /> : <UnmeasuredSpreads note={sp.note} />;
}

/** MIS-3: latest result of each F&O verification the CLI saved (read-only; they are CLI runs, some need market hours). */
export function FnoChecksPanel() {
  const q = useQuery({ queryKey: ["v1", "fno-checks"], queryFn: v1.fnoChecks });
  return (
    <div className="panel" data-testid="fno-checks">
      <div className="panel-head"><span>VERIFICATION CHECKS</span><span className="muted">latest saved result of each CLI check</span></div>
      <div className="panel-body stack-sm">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {q.data?.checks.map((c) => <FnoCheckCard key={c.id} c={c} />)}
        <OptionSpreadsSection sp={q.data?.option_spreads} />
      </div>
    </div>
  );
}
