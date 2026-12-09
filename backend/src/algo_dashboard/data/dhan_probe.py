"""M32.0 — `algod dhan-probe`: measure the Dhan facts the M32 data platform rests on (owner runs it on a trading day).

Two steps, each merging its section into `data/reports/dhan-probe-<IST date>.json` (no token is ever written):

  session (market hours)  V1 WebSocket connect + subscribe in batches of 100, 805 / 429 behaviour
                          V2 Quote / Index packet layout and the LTT epoch convention (UTC or IST-as-UTC)
                          V3 does the intraday API serve today's completed minutes, with what lag
                          V5 does the rolling-options endpoint serve the current week's contract the same day
                          V6 how far back 1-min history goes
                          V7 every trade or snapshots (does Δ day-volume equal the last traded quantity?)
  eod (15:35, 16:00, 16:30, 18:00, next 08:30)
                          V4 when the day's 1-min / 5-min / daily bars stop changing: each run snapshots them and
                             diffs against the earlier snapshots of the same session

Read-only calls only, at most `MAX_REQUESTS` REST requests per run. Raw packets are kept as hex (a few per packet type)
so the M32 parser tests get recorded fixtures."""

from __future__ import annotations

import json
import struct
import time as _time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from .layout import DataLayout

MAX_REQUESTS = 300
IST_OFFSET_S = 19_800
OFFSET_TOLERANCE_S = 900
FEED_URL = "wss://api-feed.dhan.co?version=2&token={token}&clientId={client_id}&authType=2"

HEADER = struct.Struct("<BhBi")  # feed response code, message length, exchange segment, security id (little endian)
SEGMENTS = {0: "IDX_I", 1: "NSE_EQ", 2: "NSE_FNO", 4: "BSE_EQ", 5: "MCX_COMM", 8: "BSE_FNO"}
SEGMENT_CODES = {v: k for k, v in SEGMENTS.items()}
PACKETS = {1: "index", 2: "ticker", 4: "quote", 5: "oi", 6: "prev_close", 7: "market_status", 8: "full", 50: "disconnect"}
SIZES = {1: 16, 2: 16, 4: 50, 5: 12, 6: 16, 7: 8, 8: 162, 50: 10}
_TICK = struct.Struct("<fi")
_QUOTE = struct.Struct("<fhifiiiffff")
_PREV = struct.Struct("<fi")
_OI = struct.Struct("<i")
_DISC = struct.Struct("<h")
_FULL = struct.Struct("<fhifiiiiiiffff")


def parse_packets(buf: bytes) -> list[dict[str, Any]]:
    """Every packet in one WebSocket message (several may be concatenated). An unknown code stops the walk and is
    reported with the bytes left, rather than guessing a length."""
    out: list[dict[str, Any]] = []
    off = 0
    while off + HEADER.size <= len(buf):
        code, length, seg, sid = HEADER.unpack_from(buf, off)
        size = SIZES.get(code)
        base = {"code": code, "type": PACKETS.get(code, "unknown"), "declared_len": length,
                "segment": SEGMENTS.get(seg, str(seg)), "security_id": str(sid)}
        if size is None or off + size > len(buf):
            out.append({**base, "unknown": True, "bytes_left": len(buf) - off})
            break
        body = off + HEADER.size
        if code in (1, 2):
            ltp, ltt = _TICK.unpack_from(buf, body)
            base.update(ltp=ltp, ltt=ltt)
        elif code == 4:
            ltp, ltq, ltt, atp, vol, tsq, tbq, o, c, h, lo = _QUOTE.unpack_from(buf, body)
            base.update(ltp=ltp, ltq=ltq, ltt=ltt, atp=atp, volume=vol, total_sell_qty=tsq, total_buy_qty=tbq,
                        open=o, close=c, high=h, low=lo)
        elif code == 5:
            base["oi"] = _OI.unpack_from(buf, body)[0]
        elif code == 6:
            pc, poi = _PREV.unpack_from(buf, body)
            base.update(prev_close=pc, prev_oi=poi)
        elif code == 8:
            ltp, ltq, ltt, atp, vol, _tsq, _tbq, oi, oi_hi, oi_lo, o, c, h, lo = _FULL.unpack_from(buf, body)
            base.update(ltp=ltp, ltq=ltq, ltt=ltt, atp=atp, volume=vol, oi=oi, oi_high=oi_hi, oi_low=oi_lo,
                        open=o, close=c, high=h, low=lo)
        elif code == 50:
            base["reason"] = _DISC.unpack_from(buf, body)[0]
        out.append(base)
        off += size
    return out


def ltt_convention(samples: Iterable[tuple[int, float]]) -> dict[str, Any]:
    """V2: (LTT epoch, receive time as a real UTC epoch) pairs from live trades. An LTT that reads 5 h 30 m ahead of
    the receive time is IST wall-clock time written as if it were UTC (`ist_as_utc`); one within minutes is `utc`."""
    diffs = sorted(float(ltt) - float(rx) for ltt, rx in samples if ltt)
    if not diffs:
        return {"convention": "unclear", "samples": 0}
    med = diffs[len(diffs) // 2]
    out: dict[str, Any] = {"samples": len(diffs), "median_ltt_minus_receive_s": round(med, 1)}
    if abs(med - IST_OFFSET_S) <= OFFSET_TOLERANCE_S:
        return {**out, "convention": "ist_as_utc", "median_lag_s": round(IST_OFFSET_S - med, 1)}
    if abs(med) <= OFFSET_TOLERANCE_S:
        return {**out, "convention": "utc", "median_lag_s": round(-med, 1)}
    return {**out, "convention": "unclear"}


def trade_coverage(quotes: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """V7: per instrument, the share of consecutive quote packets whose day-volume step equals the last traded
    quantity (every trade sent) rather than a larger step (snapshots that merge trades)."""
    last: dict[str, int] = {}
    equal = larger = 0
    for q in quotes:
        if q.get("type") != "quote":
            continue
        sid, vol = q["security_id"], int(q["volume"])
        prev = last.get(sid)
        last[sid] = vol
        if prev is None or vol <= prev:
            continue
        if vol - prev == int(q["ltq"]):
            equal += 1
        else:
            larger += 1
    steps = equal + larger
    return {"volume_steps": steps, "step_equals_ltq": equal, "step_larger": larger,
            "every_trade_share": round(equal / steps, 3) if steps else None,
            "verdict": None if not steps else ("every_trade" if equal / steps >= 0.95 else "snapshots")}


def minute_lag(frame: pd.DataFrame, now: datetime) -> dict[str, Any]:
    """V3: the newest completed minute served today and how many minutes it trails `now` (IST)."""
    if frame is None or len(frame.index) == 0:
        return {"served": False}
    last = pd.Timestamp(frame.index.max())
    last = last.tz_convert("Asia/Kolkata") if last.tzinfo else last.tz_localize("Asia/Kolkata")
    now_ts = pd.Timestamp(now).tz_convert("Asia/Kolkata")
    if last.date() != now_ts.date():
        return {"served": False, "last_bar": last.isoformat()}
    lag = (now_ts.floor("min") - last).total_seconds() / 60.0
    return {"served": True, "last_bar": last.isoformat(), "bars_today": int((frame.index >= last.normalize()).sum()),
            "lag_min": round(lag, 1)}


def bars_diff(old: pd.DataFrame, new: pd.DataFrame) -> dict[str, int]:
    """V4: how the same session's bars changed between two snapshots (rows added, removed, OHLCV changed)."""
    cols = [c for c in ("open", "high", "low", "close", "volume") if c in old.columns and c in new.columns]
    common = old.index.intersection(new.index)
    changed = 0
    if len(common):
        a, b = old.loc[common, cols].astype(float), new.loc[common, cols].astype(float)
        changed = int(((a - b).abs() > 1e-9).any(axis=1).sum())
    return {"added": len(new.index.difference(old.index)), "removed": len(old.index.difference(new.index)),
            "changed": changed}


@dataclass
class Budget:
    """Counts REST requests; refuses past the cap so a probe run can never become a download."""
    cap: int = MAX_REQUESTS
    used: int = 0
    calls: list[str] = field(default_factory=list)

    def take(self, what: str) -> None:
        if self.used >= self.cap:
            raise RuntimeError(f"probe request cap {self.cap} reached")
        self.used += 1
        self.calls.append(what)


def _scrub(obj: Any, secrets: list[str]) -> Any:
    text = json.dumps(obj, default=str)
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return json.loads(text)


def report_path(data_dir: Path | str, day: date) -> Path:
    return DataLayout(data_dir).reports() / f"dhan-probe-{day.isoformat()}.json"


def merge_report(data_dir: Path | str, day: date, section: str, body: dict[str, Any], secrets: list[str]) -> Path:
    """Add or replace one section of the day's report; any secret value is replaced before writing."""
    path = report_path(data_dir, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"day": day.isoformat()}
    doc[section] = body
    doc = _scrub(doc, secrets)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)
    return path


# ------------------------------------------------------------------ V1 / V2 / V7: the WebSocket


def ws_probe(url: str, instruments: list[tuple[str, str]], *, seconds: float, connect: Callable[..., Any],
             clock: Callable[[], float] = _time.time, batch: int = 100, keep_hex: int = 5) -> dict[str, Any]:
    """Connect once, subscribe `instruments` [(segment, security_id)] in Quote mode in batches of `batch`, listen for
    `seconds`. Records connect errors (e.g. HTTP 429), disconnect packets (805…), packet counts by type, LTT samples
    and a few raw packets per type as hex."""
    out: dict[str, Any] = {"instruments": len(instruments), "batches": 0, "packets": {}, "disconnects": [], "errors": []}
    samples: list[tuple[int, float]] = []
    quotes: list[dict[str, Any]] = []
    raw: dict[str, list[str]] = {}
    seen: set[str] = set()
    try:
        ws = connect(url, open_timeout=15, max_size=None)
    except Exception as exc:  # noqa: BLE001 - the probe records any connect failure (429, auth) as a fact
        out["errors"].append(f"connect: {type(exc).__name__}: {exc}")
        return out
    with ws:
        for i in range(0, len(instruments), batch):
            chunk = instruments[i:i + batch]
            ws.send(json.dumps({"RequestCode": 17, "InstrumentCount": len(chunk),
                                "InstrumentList": [{"ExchangeSegment": s, "SecurityId": sid} for s, sid in chunk]}))
            out["batches"] += 1
        end = clock() + seconds
        while clock() < end:
            try:
                msg = ws.recv(timeout=max(0.1, min(5.0, end - clock())))
            except TimeoutError:
                continue
            except Exception as exc:  # noqa: BLE001 - a closed socket ends the listen; the reason is the fact we want
                out["errors"].append(f"recv: {type(exc).__name__}: {exc}")
                break
            if isinstance(msg, str):
                out.setdefault("text_messages", []).append(msg[:500])
                continue
            rx = clock()
            for p in parse_packets(msg):
                kind = p["type"]
                out["packets"][kind] = out["packets"].get(kind, 0) + 1
                keep = raw.setdefault(kind, [])
                if len(keep) < keep_hex:
                    keep.append(msg.hex())
                if kind == "disconnect":
                    out["disconnects"].append(p["reason"])
                if kind in ("quote", "index", "ticker") and p.get("ltt"):
                    samples.append((int(p["ltt"]), rx))
                    seen.add(p["security_id"])
                if kind == "quote":
                    quotes.append(p)
            if out["disconnects"]:
                break
    out["instruments_with_data"] = len(seen)
    out["ltt"] = ltt_convention(samples)
    out["trades"] = trade_coverage(quotes)
    out["raw_hex"] = raw
    return out


# ------------------------------------------------------------------ V3 / V5 / V6: REST


def rest_session_checks(client: Any, budget: Budget, *, symbols: list[tuple[str, str]], index_id: str, now: datetime,
                        polls: int = 2, wait_s: float = 60.0, sleep: Callable[[float], None] = _time.sleep) -> dict[str, Any]:
    today = now.date().isoformat()
    v3: dict[str, Any] = {}
    for k in range(polls):
        for sym, sid in symbols:
            budget.take(f"intraday 1m {sym}")
            try:
                frame = client.intraday_minute(security_id=sid, exchange_segment="NSE_EQ", instrument="EQUITY",
                                               from_date=today, to_date=today, interval=1)
                v3.setdefault(sym, []).append({"poll": k, **minute_lag(frame, now)})
            except Exception as exc:  # noqa: BLE001
                v3.setdefault(sym, []).append({"poll": k, "error": str(exc)[:300]})
        if k + 1 < polls:
            sleep(wait_s)
            now = now + timedelta(seconds=wait_s)
    v5: dict[str, Any] = {}
    budget.take("rolling option NIFTY ATM CALL week 1")
    try:
        resp = client.rolling_option(security_id=index_id, exchange_segment="NSE_FNO", instrument="OPTIDX",
                                     from_date=today, to_date=today, interval=1, expiry_flag="WEEK", expiry_code=1,
                                     strike="ATM", drv_option_type="CALL")
        data = (resp or {}).get("data") or {}
        ce = data.get("ce") or {}
        ts = ce.get("timestamp") or []
        v5 = {"served_today": bool(ts), "bars": len(ts), "first_epoch": ts[0] if ts else None, "last_epoch": ts[-1] if ts else None}
    except Exception as exc:  # noqa: BLE001
        v5 = {"error": str(exc)[:300]}
    v6: dict[str, Any] = {"probes": []}
    sym, sid = symbols[0]
    for years in (6, 5, 4, 3, 2, 1):
        day = now.date().replace(year=now.date().year - years) + timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
        budget.take(f"intraday 1m depth {sym} -{years}y")
        try:
            frame = client.intraday_minute(security_id=sid, exchange_segment="NSE_EQ", instrument="EQUITY",
                                           from_date=day.isoformat(), to_date=(day + timedelta(days=6)).isoformat(), interval=1)
            n = len(frame.index) if frame is not None else 0
        except Exception as exc:  # noqa: BLE001
            v6["probes"].append({"years": years, "from": day.isoformat(), "error": str(exc)[:200]})
            continue
        v6["probes"].append({"years": years, "from": day.isoformat(), "bars": n})
        if n and "earliest_years" not in v6:
            v6["earliest_years"] = years
    return {"v3_intraday_today": v3, "v5_rolling_option_today": v5, "v6_one_minute_depth": v6}


# ------------------------------------------------------------------ V4: when bars stop changing


def eod_snapshot(client: Any, budget: Budget, *, symbols: list[tuple[str, str]], session: date, folder: Path,
                 label: str) -> dict[str, Any]:
    """Fetch `session`'s 1-min, 5-min and daily bars for `symbols`, save them under `folder/<label>/`, and diff each
    against every earlier snapshot of the same session."""
    folder.mkdir(parents=True, exist_ok=True)
    earlier = sorted(p.name for p in folder.iterdir() if p.is_dir() and p.name != label)
    here = folder / label
    here.mkdir(exist_ok=True)
    day = session.isoformat()
    diffs: dict[str, Any] = {}
    for sym, sid in symbols:
        for tf in ("1m", "5m", "daily"):
            budget.take(f"eod {tf} {sym}")
            try:
                if tf == "daily":
                    frame = client.historical_daily(security_id=sid, exchange_segment="NSE_EQ", instrument="EQUITY",
                                                    from_date=day, to_date=(session + timedelta(days=1)).isoformat())
                else:
                    frame = client.intraday_minute(security_id=sid, exchange_segment="NSE_EQ", instrument="EQUITY",
                                                   from_date=day, to_date=day, interval=int(tf[:-1]))
            except Exception as exc:  # noqa: BLE001
                diffs[f"{sym}/{tf}"] = {"error": str(exc)[:200]}
                continue
            frame = frame if frame is not None else pd.DataFrame()
            frame.to_parquet(here / f"{sym}-{tf}.parquet")
            row: dict[str, Any] = {"bars": len(frame.index)}
            for prev in earlier:
                old_path = folder / prev / f"{sym}-{tf}.parquet"
                if old_path.exists():
                    row[f"vs_{prev}"] = bars_diff(pd.read_parquet(old_path), frame)
            diffs[f"{sym}/{tf}"] = row
    return {"session": day, "label": label, "earlier": earlier, "series": diffs}


REST_SYMBOLS = ("RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS")


def eod_session(now_ist: datetime, calendar: Any) -> date:
    """The session an `eod` run snapshots: today once it has opened (15:35, 16:00, … 18:00), else the previous trading
    day (the next-morning 08:30 run diffs yesterday's bars)."""
    today = now_ist.date()
    window = calendar.session_window(today)
    if window is not None and now_ist.time() >= window[0]:
        return today
    return calendar.prev_trading_day(today)


def live_instruments(targets: list[Any], index_ids: Iterable[str], limit: int) -> list[tuple[str, str]]:
    """Indices first (IDX_I), then universe members (NSE_EQ), up to `limit`."""
    out = [("IDX_I", str(i)) for i in index_ids]
    out += [("NSE_EQ", t.security_id) for t in targets]
    return out[:limit]


def rest_symbols(targets: list[Any], n: int = 5) -> list[tuple[str, str]]:
    by = {t.symbol: t.security_id for t in targets}
    picked = [(s, by[s]) for s in REST_SYMBOLS if s in by]
    return (picked or [(t.symbol, t.security_id) for t in targets])[:n]
