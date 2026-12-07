import type { InstrumentV1 } from "../../api/v1";

/** Search hit buttons and selected instrument chips for deployment creation. */
export function DeploymentInstrumentChips({
  searchHits,
  picked,
  onAdd,
  onRemove,
}: {
  searchHits: InstrumentV1[] | undefined;
  picked: InstrumentV1[];
  onAdd: (it: InstrumentV1) => void;
  onRemove: (instrumentId: string) => void;
}) {
  return (
    <>
      {searchHits && searchHits.length > 0 && (
        <div className="u-d-flex u-gap-6px u-fw-wrap u-mt-6px">
          {searchHits.map((it) => (
            <button
              key={it.instrument_id}
              className="btn btn-xs"
              disabled={picked.some((p) => p.instrument_id === it.instrument_id)}
              onClick={() => onAdd(it)}
            >
              + {it.symbol} <span className="muted">{it.segment}/{it.instrument_type}</span>
            </button>
          ))}
        </div>
      )}
      {picked.length > 0 && (
        <div className="u-d-flex u-gap-6px u-fw-wrap u-mt-6px">
          {picked.map((p) => (
            <button key={p.instrument_id} className="btn btn-xs btn-amber" title="remove" onClick={() => onRemove(p.instrument_id)}>
              {p.symbol} ✕
            </button>
          ))}
        </div>
      )}
    </>
  );
}
