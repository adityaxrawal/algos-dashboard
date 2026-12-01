import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, RefreshCw, Search } from "lucide-react";
import { formatError } from "../api/client";
import { v1, TIMEFRAMES, type IngestBody, type InstrumentV1 } from "../api/v1";
import { CandlestickChart } from "../components/charts/CandlestickChart";
import { JobsPanel } from "../components/terminal/JobsPanel";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import type { BarPoint } from "../types/terminal";
import { fmtNum } from "../utils/format";
import { DataIntegrityPanel } from "./DataIntegrityPanel";

/**
 * Market Data manager (F6) — docs/guides/dashboard.md page 4:
 * coverage heatmap, ingest jobs (progress/cancel/resume/retry), gap detection,
 * data-quality findings and a candle chart viewer.
 */


export function DataPipelineView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const invalidateJobs = () => qc.invalidateQueries({ queryKey: ["v1", "jobs"] });

  // ---- view state --------------------------------------------------------
  const [coverageSource, setCoverageSource] = useState<"table" | "scan">("table");

  const [ingestSymbols, setIngestSymbols] = useState<InstrumentV1[]>([]);
  const [symQuery, setSymQuery] = useState("");
  const [tf, setTf] = useState<string>("5m");
  const [from, setFrom] = useState(() => new Date(Date.now() - 30 * 864e5).toISOString().slice(0, 10));
  const [to, setTo] = useState(() => new Date().toISOString().slice(0, 10));
  const [onGap, setOnGap] = useState<"fill" | "skip">("fill");

  const [gapTf, setGapTf] = useState<string>("5m");
  const [gapSym, setGapSym] = useState<string>("");
  const [qSym, setQSym] = useState<string>("");
  const [qTf, setQTf] = useState<string>("5m");
  const [qCheck, setQCheck] = useState<string>("");
  const [chSym, setChSym] = useState<string>("");
  const [chTf, setChTf] = useState<string>("5m");
  const [chLimit, setChLimit] = useState<number>(300);

  // ---- queries -----------------------------------------------------------
  const statusQ = useQuery({ queryKey: ["v1", "status"], queryFn: v1.status, refetchInterval: 15_000 });

  const coverageQ = useQuery({
    queryKey: ["v1", "coverage", coverageSource],
    queryFn: () => v1.coverage({ source: coverageSource }),
  });

  const searchQ = useQuery({
    queryKey: ["v1", "instruments", symQuery],
    queryFn: () => v1.instruments({ q: symQuery, limit: 8 }),
    enabled: symQuery.trim().length >= 2,
  });

  const gapsQ = useQuery({
    queryKey: ["v1", "gaps", gapTf, gapSym],
    queryFn: () => v1.gaps({ timeframe: gapTf, symbol: gapSym || undefined }),
  });

  const qualityQ = useQuery({
    queryKey: ["v1", "quality", qSym, qTf, qCheck],
    queryFn: () => v1.quality({ symbol: qSym, timeframe: qTf, check: qCheck || undefined, limit: 200 }),
    enabled: qSym.trim().length > 0,
  });

  const candlesQ = useQuery({
    queryKey: ["v1", "candles", chSym, chTf, chLimit],
    queryFn: () => v1.candles({ symbol: chSym, timeframe: chTf, limit: chLimit }),
    enabled: chSym.trim().length > 0,
  });

  // ---- mutations ---------------------------------------------------------
  const toastErr = (err: unknown) => showToast(formatError(err), "err");

  const syncM = useMutation({
    mutationFn: () => v1.syncInstruments({ refresh: true }),
    onSuccess: (r) => {
      showToast(`Instrument master sync queued (${r.job_id})`, "ok");
      void invalidateJobs();
      void statusQ.refetch();
    },
    onError: toastErr,
  });

  const ingestM = useMutation({
    mutationFn: (body: IngestBody) => v1.ingest(body),
    onSuccess: (r) => {
      showToast(`Ingest queued (${r.job_id})`, "ok");
      setSymQuery("");
      void invalidateJobs();
    },
    onError: toastErr,
  });

  // ---- derived -----------------------------------------------------------
  const coverageRows = useMemo(() => {
    const cells = coverageQ.data?.cells ?? [];
    const syms = Array.from(new Set(cells.map((c) => c.symbol))).sort();
    const byKey = new Map(cells.map((c) => [`${c.symbol}|${c.timeframe}`, c]));
    return { syms, byKey };
  }, [coverageQ.data]);

  const chartBars: BarPoint[] = useMemo(
    () =>
      (candlesQ.data?.items ?? []).map((c) => ({
        time: c.ts,
        open: Number(c.open),
        high: Number(c.high),
        low: Number(c.low),
        close: Number(c.close),
        volume: c.volume,
      })),
    [candlesQ.data],
  );

  const canSubmit = ingestSymbols.length > 0 && from <= to && !ingestM.isPending;

  const submitIngest = () => {
    if (!canSubmit) return;
    ingestM.mutate({
      symbols: ingestSymbols.map((i) => ({
        symbol: i.symbol,
        segment: i.segment,
        instrument: i.instrument_type,
        security_id: i.security_id ?? "",
      })),
      timeframe: tf,
      from,
      to,
      on_gap: onGap,
    });
  };

  const fillFromGap = async (gap: { symbol: string; timeframe: string; gap_start: string; gap_end: string }) => {
    try {
      const res = await qc.fetchQuery({
        queryKey: ["v1", "instruments", gap.symbol],
        queryFn: () => v1.instruments({ q: gap.symbol, limit: 20 }),
        staleTime: 30_000,
      });
      const hit = res.items.find((i) => i.symbol === gap.symbol.toUpperCase());
      if (!hit) {
        showToast("Instrument not in master — run SYNC MASTER first", "err");
        return;
      }
      setIngestSymbols((prev) => (prev.some((p) => p.instrument_id === hit.instrument_id) ? prev : [...prev, hit]));
      setFrom(gap.gap_start.slice(0, 10));
      setTo(gap.gap_end.slice(0, 10));
      setTf(gap.timeframe);
      showToast(`Prefilled ingest for ${gap.symbol} (${gap.gap_start.slice(0, 10)} → ${gap.gap_end.slice(0, 10)})`, "ok");
    } catch (err) {
      toastErr(err);
    }
  };

  const st = statusQ.data;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {/* ---- status strip ---- */}
      <div className="panel">
        <div className="panel-head">
          <span>MARKET DATA — SYSTEM</span>
          <div style={{ display: "flex", gap: 6 }}>
            <span className={`badge ${st?.dhan.credentials_configured ? "badge-pos" : "badge-neg"}`}>
              DHAN {st?.dhan.credentials_configured ? "CONFIGURED" : "MISSING"}
            </span>
            <span className="badge">SCHEMA v{st?.db.schema_version ?? "…"}</span>
            <button className="btn btn-xs" disabled={syncM.isPending} onClick={() => syncM.mutate()}>
              <Download size={11} /> SYNC MASTER
            </button>
          </div>
        </div>
        <div className="panel-body" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <div className="kpi-box"><div className="kpi-label">INSTRUMENTS</div><div className="kpi-val">{fmtNum(st?.instruments.rows ?? 0, 0)}</div></div>
          <div className="kpi-box"><div className="kpi-label">COVERAGE CELLS</div><div className="kpi-val">{fmtNum(st?.data.coverage_cells ?? 0, 0)}</div></div>
          {TIMEFRAMES.map((t) => (
            <div className="kpi-box" key={t}>
              <div className="kpi-label">{t.toUpperCase()} FILES</div>
              <div className="kpi-val">{st?.data.symbols_with_files?.[t] ?? 0}</div>
            </div>
          ))}
        </div>
      </div>

      {/* ---- coverage heatmap ---- */}
      <div className="panel">
        <div className="panel-head">
          <span>COVERAGE ({coverageSource === "table" ? "BOOKKEEPING" : "PARQUET SCAN"})</span>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>
              {coverageQ.data?.generated_at ?? ""}
            </span>
            <button
              className={`btn btn-xs ${coverageSource === "table" ? "btn-amber" : ""}`}
              onClick={() => setCoverageSource(coverageSource === "table" ? "scan" : "table")}
              title="Toggle bookkeeping table vs live parquet scan"
            >
              <RefreshCw size={11} /> {coverageSource === "table" ? "RE-SCAN" : "TABLE"}
            </button>
          </div>
        </div>
        <div className="panel-body">
          {coverageQ.isPending && <div className="mono muted">LOADING…</div>}
          {coverageQ.isError && <ErrorCard err={coverageQ.error} onRetry={() => void coverageQ.refetch()} />}
          {coverageQ.data && coverageRows.syms.length === 0 && (
            <div className="mono muted">NO DATA — queue an ingest below, or run an instrument sync.</div>
          )}
          {coverageRows.syms.length > 0 && (
            <div className="table-wrap">
              <table className="term-table">
                <thead>
                  <tr>
                    <th>SYMBOL</th>
                    {TIMEFRAMES.map((t) => <th key={t}>{t.toUpperCase()}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {coverageRows.syms.map((sym) => (
                    <tr key={sym}>
                      <td className="amber">{sym}</td>
                      {TIMEFRAMES.map((t) => {
                        const cell = coverageRows.byKey.get(`${sym}|${t}`);
                        return (
                          <td key={t} className={cell ? "cyan" : "muted"}>
                            {cell ? (
                              <button
                                className="btn btn-xs"
                                title={`${cell.first_ts} → ${cell.last_ts}`}
                                onClick={() => { setChSym(sym); setChTf(t); setQSym(sym); setQTf(t); }}
                              >
                                {fmtNum(cell.bar_count, 0)}
                              </button>
                            ) : (
                              "—"
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* ---- ingest form + jobs ---- */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-head"><span>INGEST</span></div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div style={{ position: "relative" }}>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  className="input"
                  placeholder="search symbol (min 2 chars)…"
                  value={symQuery}
                  onChange={(e) => setSymQuery(e.target.value.toUpperCase())}
                />
              </div>
              {searchQ.data && searchQ.data.items.length > 0 && symQuery.trim().length >= 2 && (
                <div style={{ border: "1px solid var(--border)", marginTop: 4, maxHeight: 160, overflowY: "auto" }}>
                  {searchQ.data.items.map((it) => (
                    <button
                      key={it.instrument_id}
                      className="btn btn-xs"
                      style={{ display: "flex", width: "100%", justifyContent: "space-between" }}
                      onClick={() => {
                        setIngestSymbols((prev) =>
                          prev.some((p) => p.instrument_id === it.instrument_id) ? prev : [...prev, it],
                        );
                        setSymQuery("");
                      }}
                    >
                      <span>{it.symbol}</span>
                      <span className="muted">{it.segment} · {it.instrument_type} · {it.kind}</span>
                    </button>
                  ))}
                </div>
              )}
              {searchQ.data && searchQ.data.items.length === 0 && symQuery.trim().length >= 2 && (
                <div className="mono muted" style={{ fontSize: "var(--fs-micro)", marginTop: 4 }}>
                  no matches — SYNC MASTER first?
                </div>
              )}
            </div>

            {ingestSymbols.length > 0 && (
              <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                {ingestSymbols.map((s) => (
                  <span key={s.instrument_id} className="badge badge-amber" style={{ cursor: "pointer" }}
                    onClick={() => setIngestSymbols((prev) => prev.filter((p) => p.instrument_id !== s.instrument_id))}
                    title="remove">
                    {s.symbol} ✕
                  </span>
                ))}
              </div>
            )}

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
              <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                TIMEFRAME
                <select className="select" style={{ display: "block", width: "100%" }} value={tf} onChange={(e) => setTf(e.target.value)}>
                  {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
              </label>
              <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                ON GAP
                <select className="select" style={{ display: "block", width: "100%" }} value={onGap} onChange={(e) => setOnGap(e.target.value as "fill" | "skip")}>
                  <option value="fill">fill (merge)</option>
                  <option value="skip">skip</option>
                </select>
              </label>
              <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                FROM
                <input className="input" type="date" style={{ display: "block", width: "100%" }} value={from} onChange={(e) => setFrom(e.target.value)} />
              </label>
              <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                TO
                <input className="input" type="date" style={{ display: "block", width: "100%" }} value={to} onChange={(e) => setTo(e.target.value)} />
              </label>
            </div>

            <div style={{ display: "flex", gap: 6 }}>
              <button className="btn btn-amber" disabled={!canSubmit} onClick={submitIngest}>
                <Download size={11} /> {ingestM.isPending ? "QUEUEING…" : "START INGEST"}
              </button>
              {from > to && <span className="mono neg" style={{ fontSize: "var(--fs-micro)" }}>from must be ≤ to</span>}
            </div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <span>JOBS</span>
            <button className="btn btn-xs" onClick={() => qc.invalidateQueries({ queryKey: ["v1", "jobs"] })}>
              REFRESH
            </button>
          </div>
          <JobsPanel maxHeight={320} />
        </div>
      </div>

      {/* ---- gaps + quality ---- */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-head">
            <span>GAPS</span>
            <div style={{ display: "flex", gap: 6 }}>
              <input className="input" placeholder="symbol (opt)" style={{ width: 110 }} value={gapSym}
                onChange={(e) => setGapSym(e.target.value.toUpperCase())} />
              <select className="select" value={gapTf} onChange={(e) => setGapTf(e.target.value)}>
                {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </div>
          </div>
          <div className="panel-body" style={{ maxHeight: 260, overflowY: "auto" }}>
            {gapsQ.isPending && <div className="mono muted">SCANNING…</div>}
            {gapsQ.isError && <ErrorCard err={gapsQ.error} onRetry={() => void gapsQ.refetch()} />}
            {gapsQ.data && gapsQ.data.items.length === 0 && (
              <div className="mono muted">NO GAPS — coverage is contiguous (within calendar years 2024+).</div>
            )}
            {gapsQ.data && gapsQ.data.items.length > 0 && (
              <div className="table-wrap">
                <table className="term-table">
                  <thead><tr><th>SYMBOL</th><th>KIND</th><th>FROM</th><th>TO</th><th>MISSING</th><th /></tr></thead>
                  <tbody>
                    {gapsQ.data.items.map((g, i) => (
                      <tr key={`${g.symbol}-${g.gap_start}-${i}`}>
                        <td className="amber">{g.symbol}</td>
                        <td className={g.kind === "missing_day" ? "neg" : "cyan"}>{g.kind}</td>
                        <td className="mono">{g.gap_start}</td>
                        <td className="mono">{g.gap_end}</td>
                        <td className="r">{g.missing_bars}</td>
                        <td>
                          <button className="btn btn-xs" onClick={() => void fillFromGap(g)}>FILL</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <span>DATA QUALITY</span>
            <div style={{ display: "flex", gap: 6 }}>
              <input className="input" placeholder="symbol" style={{ width: 110 }} value={qSym}
                onChange={(e) => setQSym(e.target.value.toUpperCase())} />
              <select className="select" value={qTf} onChange={(e) => setQTf(e.target.value)}>
                {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
              <select className="select" value={qCheck} onChange={(e) => setQCheck(e.target.value)}>
                <option value="">ALL CHECKS</option>
                {["ohlc_violation", "non_positive_price", "zero_volume", "duplicate_timestamp", "misaligned_bucket"].map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
            </div>
          </div>
          <div className="panel-body" style={{ maxHeight: 260, overflowY: "auto" }}>
            {qSym.trim().length === 0 && <div className="mono muted">PICK A SYMBOL (or click a coverage cell).</div>}
            {qualityQ.isPending && qSym && <div className="mono muted">SCANNING…</div>}
            {qualityQ.isError && <ErrorCard err={qualityQ.error} onRetry={() => void qualityQ.refetch()} />}
            {qualityQ.data && qualityQ.data.items.length === 0 && (
              <div className="mono pos">PASS — 0 FINDINGS ({qualityQ.data.checks_run.join(", ")})</div>
            )}
            {qualityQ.data && qualityQ.data.items.length > 0 && (
              <div className="table-wrap">
                <table className="term-table">
                  <thead><tr><th>TS (UTC)</th><th>CHECK</th><th>SEV</th><th>DETAIL</th></tr></thead>
                  <tbody>
                    {qualityQ.data.items.map((f, i) => (
                      <tr key={`${f.check}-${f.ts}-${i}`}>
                        <td className="mono">{f.ts}</td>
                        <td className="cyan">{f.check}</td>
                        <td className={f.severity === "error" ? "neg" : f.severity === "warning" ? "amber" : "muted"}>{f.severity}</td>
                        <td className="mono muted">{f.detail}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* ---- chart viewer ---- */}
      <div className="panel" style={{ minHeight: 360, display: "flex", flexDirection: "column" }}>
        <div className="panel-head">
          <span>CANDLES {chSym ? `(${chSym} · ${chTf})` : ""}</span>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <Search size={11} className="muted" />
            <input className="input" placeholder="symbol" style={{ width: 110 }} value={chSym}
              onChange={(e) => setChSym(e.target.value.toUpperCase())} />
            <select className="select" value={chTf} onChange={(e) => setChTf(e.target.value)}>
              {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
            <select className="select" value={chLimit} onChange={(e) => setChLimit(Number(e.target.value))}>
              {[100, 300, 500, 1000].map((n) => <option key={n} value={n}>{n} bars</option>)}
            </select>
          </div>
        </div>
        <div className="panel-body chart-fill" style={{ padding: 0, flex: 1, minHeight: 300 }}>
          {chSym.trim().length === 0 && (
            <div className="mono muted" style={{ padding: 12 }}>PICK A SYMBOL (coverage cell click works).</div>
          )}
          {candlesQ.isPending && chSym && <div className="mono muted" style={{ padding: 12 }}>LOADING…</div>}
          {candlesQ.isError && <div style={{ padding: 12 }}><ErrorCard err={candlesQ.error} onRetry={() => void candlesQ.refetch()} /></div>}
          {candlesQ.data && chartBars.length === 0 && (
            <div className="mono muted" style={{ padding: 12 }}>NO CANDLES for {chSym}/{chTf}.</div>
          )}
          {chartBars.length > 0 && <CandlestickChart bars={chartBars} />}
        </div>
      </div>
      <DataIntegrityPanel />
    </div>
  );
}
