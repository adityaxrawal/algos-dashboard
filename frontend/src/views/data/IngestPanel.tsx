import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { formatError } from "../../api/errors";
import { TIMEFRAMES, v1, type IngestBody, type InstrumentV1 } from "../../api/v1";
import { HCell } from "../../components/ui";
import { useTerminalStore } from "../../store/terminalStore";

function SymbolSearchHits({
  items,
  queryReady,
  onPick,
}: {
  items: InstrumentV1[] | undefined;
  queryReady: boolean;
  onPick: (it: InstrumentV1) => void;
}) {
  if (!items || !queryReady) return null;
  if (items.length === 0) {
    return <div className="mono muted u-fs-micro u-mt-4px">no matches — SYNC MASTER first?</div>;
  }
  return (
    <div className="u-b-1px-solid-border u-mt-4px u-maxh-160px u-ovy-auto">
      {items.map((it) => (
        <button key={it.instrument_id} className="btn btn-xs u-d-flex u-w-100 u-jc-space-between" onClick={() => onPick(it)}>
          <span>{it.symbol}</span>
          <span className="muted">{it.segment} · {it.instrument_type} · {it.kind}</span>
        </button>
      ))}
    </div>
  );
}

function IngestSymbolChips({ items, onRemove }: { items: InstrumentV1[]; onRemove: (id: string) => void }) {
  if (items.length === 0) return null;
  return (
    <div className="u-d-flex u-gap-4px u-fw-wrap">
      {items.map((s) => (
        <button
          key={s.instrument_id}
          type="button"
          className="badge badge-amber u-cur-pointer"
          style={{ border: "none" }}
          onClick={() => onRemove(s.instrument_id)}
          title="remove"
        >
          {s.symbol} ✕
        </button>
      ))}
    </div>
  );
}

function toIngestSymbols(items: InstrumentV1[]) {
  return items.map((i) => ({
    symbol: i.symbol, segment: i.segment, instrument: i.instrument_type, security_id: i.security_id ?? "",
  }));
}

function useIngestSubmission(
  ingestSymbols: InstrumentV1[],
  tf: string,
  from: string,
  to: string,
  onGap: "fill" | "skip",
  onQueued: () => void,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const ingestM = useMutation({
    mutationFn: (body: IngestBody) => v1.ingest(body),
    onSuccess: (r) => {
      showToast(`Ingest queued (${r.job_id})`, "ok");
      onQueued();
      void qc.invalidateQueries({ queryKey: ["v1", "jobs"] });
    },
    onError: (err) => showToast(formatError(err), "err"),
  });
  const canSubmit = ingestSymbols.length > 0 && from <= to && !ingestM.isPending;
  const submit = () => {
    if (!canSubmit) return;
    ingestM.mutate({ symbols: toIngestSymbols(ingestSymbols), timeframe: tf, from, to, on_gap: onGap });
  };
  return { canSubmit, isPending: ingestM.isPending, submit };
}

function IngestParamsGrid({
  tf, setTf, onGap, setOnGap, from, setFrom, to, setTo,
}: {
  tf: string; setTf: (v: string) => void;
  onGap: "fill" | "skip"; setOnGap: (v: "fill" | "skip") => void;
  from: string; setFrom: (v: string) => void;
  to: string; setTo: (v: string) => void;
}) {
  return (
    <div className="u-d-grid u-gtc-1fr-1fr u-gap-6px">
      <label className="mono fs-micro">
        TIMEFRAME
        <select className="select u-d-block u-w-100" value={tf} onChange={(e) => setTf(e.target.value)}>
          {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
      </label>
      <label className="mono fs-micro">
        ON GAP
        <select className="select u-d-block u-w-100" value={onGap} onChange={(e) => setOnGap(e.target.value as "fill" | "skip")}>
          <option value="fill">fill (merge)</option>
          <option value="skip">skip</option>
        </select>
      </label>
      <label className="mono fs-micro">FROM<input className="input u-d-block u-w-100" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
      <label className="mono fs-micro">TO<input className="input u-d-block u-w-100" type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
    </div>
  );
}

/** Market data ingest form with symbol search and gap-prefill support. */
export function IngestPanel({
  ingestSymbols,
  setIngestSymbols,
  tf,
  setTf,
  from,
  setFrom,
  to,
  setTo,
}: {
  ingestSymbols: InstrumentV1[];
  setIngestSymbols: React.Dispatch<React.SetStateAction<InstrumentV1[]>>;
  tf: string;
  setTf: (v: string) => void;
  from: string;
  setFrom: (v: string) => void;
  to: string;
  setTo: (v: string) => void;
}) {
  const [symQuery, setSymQuery] = useState("");
  const [onGap, setOnGap] = useState<"fill" | "skip">("fill");
  const queryReady = symQuery.trim().length >= 2;
  const searchQ = useQuery({
    queryKey: ["v1", "instruments", symQuery],
    queryFn: () => v1.instruments({ q: symQuery, limit: 8 }),
    enabled: queryReady,
  });
  const { canSubmit, isPending, submit } = useIngestSubmission(ingestSymbols, tf, from, to, onGap, () => setSymQuery(""));
  const addSymbol = (it: InstrumentV1) => {
    setIngestSymbols((prev) => (prev.some((p) => p.instrument_id === it.instrument_id) ? prev : [...prev, it]));
    setSymQuery("");
  };
  return (
    <HCell span={4}>
      <div className="panel">
        <div className="panel-head"><span>INGEST</span></div>
        <div className="panel-body u-d-flex u-fd-column u-gap-8px">
          <div className="u-pos-relative">
            <div className="u-d-flex u-gap-6px">
              <label className="u-d-flex u-fd-column u-gap-3px u-flex-1"><span className="muted mono fs-micro">SYMBOL SEARCH</span>
                <input className="input" placeholder="min 2 chars…" value={symQuery} onChange={(e) => setSymQuery(e.target.value.toUpperCase())} /></label>
            </div>
            <SymbolSearchHits items={searchQ.data?.items} queryReady={queryReady} onPick={addSymbol} />
          </div>
          <IngestSymbolChips items={ingestSymbols} onRemove={(id) => setIngestSymbols((prev) => prev.filter((p) => p.instrument_id !== id))} />
          <IngestParamsGrid tf={tf} setTf={setTf} onGap={onGap} setOnGap={setOnGap} from={from} setFrom={setFrom} to={to} setTo={setTo} />
          <div className="u-d-flex u-gap-6px">
            <button className="btn btn-amber" disabled={!canSubmit} onClick={submit}>
              <Download size={11} /> {isPending ? "QUEUEING…" : "START INGEST"}
            </button>
            {from > to && <span className="mono neg fs-micro">from must be ≤ to</span>}
          </div>
        </div>
      </div>
    </HCell>
  );
}
