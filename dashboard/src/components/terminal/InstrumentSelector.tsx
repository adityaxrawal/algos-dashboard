import { useEffect, useRef, useState } from "react";
import { Plus, RefreshCw, Search, X } from "lucide-react";
import { api, formatError } from "../../api/client";
import type { InstrumentSearchItemDTO, StrategySpecDTO, SymbolSpec } from "../../types/terminal";

interface Props {
  strategy: string;
  spec?: StrategySpecDTO;
  value: SymbolSpec[];
  onChange: (next: SymbolSpec[]) => void;
  disabled?: boolean;
  disabledReason?: string;
  onRefreshMaster?: (segment: string) => void;
}

export function InstrumentSelector({
  strategy,
  spec,
  value,
  onChange,
  disabled = false,
  disabledReason,
  onRefreshMaster,
}: Props) {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<"all" | "logical" | "contract">("all");
  const [segment, setSegment] = useState<string>("");
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [items, setItems] = useState<InstrumentSearchItemDTO[]>([]);
  const [cachedSegments, setCachedSegments] = useState<string[]>([]);
  const reqEpoch = useRef(0);

  const maxSymbols = spec?.max_symbols ?? null;
  const minSymbols = spec?.min_symbols ?? 1;
  const supportedTypes = spec?.supported_instruments ?? [];
  const supportsEq = supportedTypes.includes("EQUITY");
  const supportsFno = supportedTypes.some((t) => ["FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"].includes(t));

  useEffect(() => {
    if (!open && !query.trim()) return;
    const ctrl = new AbortController();
    const myEpoch = ++reqEpoch.current;
    const timer = window.setTimeout(async () => {
      setLoading(true);
      setErr(null);
      try {
        const res = await api.searchInstruments(
          {
            q: query.trim(),
            strategy,
            segment: segment || undefined,
            mode,
            limit: 40,
          },
          ctrl.signal,
        );
        if (myEpoch !== reqEpoch.current) return;
        setItems(res.items);
        setCachedSegments(res.cached_segments);
      } catch (e) {
        if (ctrl.signal.aborted || myEpoch !== reqEpoch.current) return;
        setErr(formatError(e));
      } finally {
        if (myEpoch === reqEpoch.current) setLoading(false);
      }
    }, 180);

    return () => {
      window.clearTimeout(timer);
      ctrl.abort();
    };
  }, [query, strategy, segment, mode, open]);

  const toSymbolSpec = (item: InstrumentSearchItemDTO): SymbolSpec => ({
    symbol: item.symbol,
    segment: item.segment,
    instrument: item.instrument,
    security_id: item.security_id || "",
    lot_size: item.lot_size || 1,
    margin_pct: item.margin_pct ?? (item.instrument.startsWith("FUT") ? 0.12 : 1.0),
  });

  const isSelected = (item: InstrumentSearchItemDTO) =>
    value.some(
      (s) =>
        s.symbol.toUpperCase() === item.symbol.toUpperCase() &&
        s.segment === item.segment &&
        s.instrument === item.instrument,
    );

  const selectItem = (item: InstrumentSearchItemDTO) => {
    if (disabled) return;
    const nextSpec = toSymbolSpec(item);
    if (maxSymbols === 1) {
      onChange([nextSpec]);
      setOpen(false);
      return;
    }
    if (isSelected(item)) return;
    if (maxSymbols !== null && value.length >= maxSymbols) return;
    onChange([...value, nextSpec]);
  };

  const removeAt = (idx: number) => {
    if (disabled) return;
    if (value.length <= minSymbols) return;
    onChange(value.filter((_, i) => i !== idx));
  };

  const missingCsvs: string[] = [];
  if (supportsEq && !cachedSegments.includes("NSE_EQ")) missingCsvs.push("NSE_EQ");
  if (supportsFno && !cachedSegments.includes("NSE_FNO")) missingCsvs.push("NSE_FNO");

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
          INSTRUMENTS ({value.length}
          {maxSymbols ? `/${maxSymbols}` : ""}) · ALLOWED: {supportedTypes.join("/") || "ALL"}
        </span>
        {disabled && disabledReason && (
          <span className="badge badge-live">{disabledReason}</span>
        )}
      </div>

      {/* Selected symbol chips */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
        {value.map((s, i) => (
          <span
            key={`${s.symbol}-${s.segment}-${s.instrument}-${i}`}
            className="badge badge-cyan"
            style={{ display: "inline-flex", alignItems: "center", gap: 4, padding: "2px 6px" }}
          >
            <span>
              {s.symbol} · {s.instrument}
              {s.lot_size && s.lot_size > 1 ? ` · L${s.lot_size}` : ""}
              {s.security_id ? ` #${s.security_id}` : s.segment === "NSE_FNO" ? " (nearest)" : ""}
            </span>
            {!disabled && value.length > minSymbols && (
              <button
                type="button"
                onClick={() => removeAt(i)}
                style={{ background: "none", border: "none", color: "inherit", cursor: "pointer", padding: 0, display: "inline-flex" }}
                title="Remove instrument"
              >
                <X size={10} />
              </button>
            )}
          </span>
        ))}
      </div>

      {/* Search bar */}
      {!disabled && (
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap", alignItems: "center" }}>
            <div style={{ position: "relative", flex: "1 1 180px" }}>
              <Search size={11} style={{ position: "absolute", left: 6, top: 7, color: "var(--text-muted)" }} />
              <input
                className="input"
                style={{ width: "100%", paddingLeft: 22 }}
                placeholder={maxSymbols === 1 ? "Search to replace instrument (e.g. NIFTY, BANKNIFTY, RELIANCE)..." : "Search instruments to add to basket..."}
                value={query}
                onFocus={() => setOpen(true)}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setOpen(true);
                }}
              />
            </div>
            <select
              className="select"
              value={mode}
              onChange={(e) => {
                setMode(e.target.value as "all" | "logical" | "contract");
                setOpen(true);
              }}
              title="Logical underlying (auto-rolls nearest expiry) vs specific contract"
            >
              <option value="all">ALL TYPES</option>
              <option value="logical">LOGICAL (AUTO-EXPIRY)</option>
              <option value="contract">CONTRACTS / EQ</option>
            </select>
            <select
              className="select"
              value={segment}
              onChange={(e) => {
                setSegment(e.target.value);
                setOpen(true);
              }}
            >
              <option value="">ALL SEGMENTS</option>
              {supportsEq && <option value="NSE_EQ">NSE_EQ</option>}
              {supportsFno && <option value="NSE_FNO">NSE_FNO</option>}
            </select>
            <button type="button" className="btn btn-xs" onClick={() => setOpen((v) => !v)}>
              {open ? "HIDE" : "BROWSE"}
            </button>
          </div>

          {open && (
            <div
              style={{
                border: "1px solid var(--border)",
                background: "var(--bg-canvas)",
                maxHeight: 210,
                overflow: "auto",
                padding: 4,
                display: "flex",
                flexDirection: "column",
                gap: 3,
              }}
            >
              {missingCsvs.length > 0 && (
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, padding: "3px 4px", borderBottom: "1px solid var(--border)" }}>
                  <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
                    Instrument master not cached for {missingCsvs.join(", ")} (showing seeds &amp; stored bars)
                  </span>
                  {onRefreshMaster && (
                    <div style={{ display: "flex", gap: 4 }}>
                      {missingCsvs.map((seg) => (
                        <button
                          key={seg}
                          type="button"
                          className="btn btn-xs"
                          onClick={() => onRefreshMaster(seg)}
                        >
                          <RefreshCw size={10} /> SYNC {seg}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {loading && <div className="mono muted" style={{ fontSize: "var(--fs-micro)", padding: 4 }}>SEARCHING...</div>}
              {err && <div className="mono neg" style={{ fontSize: "var(--fs-micro)", padding: 4 }}>{err}</div>}
              {!loading && !err && items.length === 0 && (
                <div className="mono muted" style={{ fontSize: "var(--fs-micro)", padding: 4 }}>
                  No matching instruments for {strategy}. Sync Instrument Master or broaden filter.
                </div>
              )}
              {items.map((item, idx) => {
                const selected = isSelected(item);
                const full = maxSymbols !== 1 && maxSymbols !== null && value.length >= maxSymbols;
                return (
                  <button
                    key={`${item.symbol}-${item.segment}-${item.instrument}-${item.security_id}-${idx}`}
                    type="button"
                    disabled={selected || (full && maxSymbols !== 1)}
                    onClick={() => selectItem(item)}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      textAlign: "left",
                      background: selected ? "rgba(0, 200, 255, 0.08)" : "transparent",
                      border: "1px solid transparent",
                      borderBottomColor: "var(--border)",
                      padding: "4px 6px",
                      color: "var(--text-primary)",
                      cursor: selected || full ? "default" : "pointer",
                      fontSize: "var(--fs-micro)",
                    }}
                    className="mono"
                  >
                    <span>
                      <strong className="amber">{item.symbol}</strong>{" "}
                      <span className="muted">
                        {item.segment} · {item.instrument}
                        {item.kind === "logical" ? " · AUTO-EXPIRY" : item.expiry ? ` · EXP ${item.expiry}` : ""}
                        {item.lot_size > 1 ? ` · LOT ${item.lot_size}` : ""}
                      </span>
                    </span>
                    <span style={{ display: "inline-flex", gap: 4, alignItems: "center" }}>
                      {item.bars?.["5m"] && <span className="badge badge-pos">5m</span>}
                      {item.bars?.daily && <span className="badge badge-pos">1D</span>}
                      {selected ? (
                        <span className="badge badge-cyan">SELECTED</span>
                      ) : (
                        <span className="badge badge-muted" style={{ display: "inline-flex", alignItems: "center", gap: 2 }}>
                          <Plus size={9} /> {maxSymbols === 1 ? "USE" : "ADD"}
                        </span>
                      )}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
