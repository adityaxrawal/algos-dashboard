"""NSE public archives (QS-DATA-06): fetch, keep the raw file, parse, log, and stamp point-in-time availability.

Datasets (one file per trade date, all verified live 2026-12-03):

| name           | file                                   | content                                         |
|----------------|----------------------------------------|-------------------------------------------------|
| bhavcopy       | sec_bhavdata_full_DDMMYYYY.csv         | every NSE cash security: OHLC, volume, delivery |
| fo_ban         | fo_secban_DDMMYYYY.csv                 | securities in the F&O ban period for that date  |
| participant_oi | fao_participant_oi_DDMMYYYY.csv        | open interest by Client / DII / FII / Pro       |
| index_close    | ind_close_all_DDMMYYYY.csv             | official OHLC of every NSE index                |
| fo_bhavcopy_legacy | fo<DD><MON><YYYY>bhav.csv.zip (to 2024-07-05) | F&O contracts: expiry, strike, OHLC, settle, OI |
| fo_bhavcopy    | BhavCopy_NSE_FO_0_0_0_YYYYMMDD_F_0000.csv.zip (2024-07-08 on) | as above + lot size (UDiFF) |

The two F&O bhavcopies (added in M19, verified live 2026-12-05) keep the whole file raw but parse INDEX derivatives
only (FUTIDX/OPTIDX): expiry dates, NSE settlement prices and (UDiFF) lot sizes for index F&O backtests.

Pitfalls this module handles:
- On a holiday or weekend NSE answers the bhavcopy URL with **200 and the previous session's file**. Every parser
  checks the date inside the file; a mismatch raises ``NoSession``. Other files answer 404 (an HTML page).
- 404 is ``not_published``, not a holiday: it can also mean "not out yet" or "missing at source". Exception (fix plan
  P1-5): a 404 on a weekday the NSE calendar lists as a holiday is ``no_session`` (final; ``--recheck-missing`` asks again).
- ``available_at`` is the earliest UTC time a strategy may use a row. End-of-day files: 21:00 IST on the trade
  date (they appear ~18:00–19:30). The ban list for date D is published the evening before: 08:00 IST on D.
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Protocol

import pandas as pd
import requests

from ..clock import IST, UTC, Clock, RealClock, utc_iso
from ..config import ensure_within
from ..db import Database
from ..errors import atomic_write_bytes, atomic_write_text
from .store import _atomic_write_parquet, _file_lock

logger = logging.getLogger(__name__)

BASE_URL = "https://nsearchives.nseindia.com"
USER_AGENT = "Mozilla/5.0 (compatible; research-client)"


class ParseError(ValueError):
    """The response is not the expected file (e.g. an HTML error page or a changed layout)."""


class NoSession(ValueError):
    """The file is for a different date than requested: the market was closed on the requested date."""


# --- parsers ---------------------------------------------------------------------------------------------------------


def _text(raw: bytes) -> str:
    if raw[:4] == b"PK\x03\x04":
        raise ParseError("got an Excel/zip file, not a CSV (NSE sometimes serves .xlsx under a .csv name)")
    text = raw.decode("utf-8-sig", errors="replace")
    if text.lstrip().lower().startswith(("<!doctype", "<html")):
        raise ParseError("got an HTML page, not a CSV")
    return text


def _require_date(found: date, wanted: date, what: str) -> None:
    if found != wanted:
        raise NoSession(f"{what} is dated {found}, requested {wanted}")


def _num(value: str) -> float:
    value = value.strip().replace(",", "")
    if value in {"", "-", "NA", "N/A"}:
        return float("nan")
    return float(value)


def _snake(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


_BHAV_COLUMNS = {
    "SYMBOL": "symbol",
    "SERIES": "series",
    "PREV_CLOSE": "prev_close",
    "OPEN_PRICE": "open",
    "HIGH_PRICE": "high",
    "LOW_PRICE": "low",
    "LAST_PRICE": "last",
    "CLOSE_PRICE": "close",
    "AVG_PRICE": "vwap",
    "TTL_TRD_QNTY": "volume",
    "TURNOVER_LACS": "turnover_lacs",
    "NO_OF_TRADES": "trades",
    "DELIV_QTY": "deliv_qty",
    "DELIV_PER": "deliv_per",
}


def _xlsx_to_csv(raw: bytes) -> bytes:
    """NSE sometimes serves an .xlsx workbook at a .csv URL (bhavcopy 2022-08-08): convert the first sheet."""
    import openpyxl

    try:
        sheet = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True).worksheets[0]
    except Exception as exc:
        raise ParseError(f"unreadable Excel file: {exc}") from exc
    out = io.StringIO()
    writer = csv.writer(out)
    for row in sheet.iter_rows(values_only=True):
        writer.writerow(["" if v is None else v for v in row])
    return out.getvalue().encode()


def _is_xlsx(raw: bytes) -> bool:
    if raw[:4] != b"PK\x03\x04":
        return False
    try:
        return "xl/workbook.xml" in zipfile.ZipFile(io.BytesIO(raw)).namelist()
    except zipfile.BadZipFile:
        return False


def _unzip_single(raw: bytes, what: str) -> bytes:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
        names = [n for n in zf.namelist() if not n.endswith("/")]
    except zipfile.BadZipFile as exc:
        raise ParseError(f"{what}: not a zip file") from exc
    if len(names) != 1:
        raise ParseError(f"{what}: expected one file in the zip, got {names}")
    return zf.read(names[0])


def parse_bhavcopy(raw: bytes, trade_date: date) -> pd.DataFrame:
    if _is_xlsx(raw):
        raw = _xlsx_to_csv(raw)
    rows = list(csv.reader(io.StringIO(_text(raw))))
    if not rows or [c.strip() for c in rows[0]][:3] != ["SYMBOL", "SERIES", "DATE1"]:
        raise ParseError("bhavcopy header not recognised")
    header = [c.strip() for c in rows[0]]
    records = []
    for row in rows[1:]:
        if not any(c.strip() for c in row):
            continue
        rec = dict(zip(header, (c.strip() for c in row), strict=False))
        _require_date(datetime.strptime(rec["DATE1"], "%d-%b-%Y").date(), trade_date, "bhavcopy")
        out: dict[str, object] = {}
        for src, dst in _BHAV_COLUMNS.items():
            out[dst] = rec[src] if dst in ("symbol", "series") else _num(rec[src])
        records.append(out)
    if not records:
        raise ParseError("bhavcopy has no rows")
    return pd.DataFrame.from_records(records)


# Header variants seen: "... Date 02-DEC-2026:", "Sr. No.,... Date 02-Jan-2008", "... Date 01-Apr-2008 : Nil",
# "... Date 04-January-2010: NIL", "... Date 01-Jan-2014,"
_BAN_HEADER = re.compile(r"Securities in Ban For Trade Date\s+(\d{1,2}-[A-Za-z]{3,9}-\d{4})", re.IGNORECASE)


_MONTH_TYPOS = {"Decemebr": "December"}  # spellings NSE actually published


def _parse_day(text: str, formats: tuple[str, ...] = ("%d-%b-%Y", "%d-%B-%Y")) -> date:
    cleaned = text.strip().title()
    for typo, month in _MONTH_TYPOS.items():
        cleaned = cleaned.replace(typo, month)
    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise ParseError(f"date not recognised: {text!r}")


def parse_fo_ban(raw: bytes, trade_date: date) -> pd.DataFrame:
    lines = [ln.strip() for ln in _text(raw).splitlines() if ln.strip()]
    m = _BAN_HEADER.search(lines[0]) if lines else None
    if not m:
        raise ParseError("ban list header not recognised")
    _require_date(_parse_day(m.group(1)), trade_date, "ban list")
    symbols = []
    for ln in lines[1:]:
        parts = [p.strip().upper() for p in ln.split(",") if p.strip()]
        if parts:
            symbols.append(parts[-1])
    return pd.DataFrame({"symbol": pd.Series(symbols, dtype="object")})


# "Dec 02, 2026", "January 16, 2012", "Apr 15,2025", "Sep 04 2019", "Feb 28 ,2020", 'Aug 19,"2024"""""' (quotes
# stripped first) and "Jun 08" with no year at all (2021-06-08), where the year is taken from the requested date.
_OI_TITLE = re.compile(r"as on ([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:\s*,?\s*(\d{4}))?")
# Some 2014 files have the title but no header row; their columns are the ones every other file names.
_OI_HEADER = [
    "Client Type", "Future Index Long", "Future Index Short", "Future Stock Long", "Future Stock Short",
    "Option Index Call Long", "Option Index Put Long", "Option Index Call Short", "Option Index Put Short",
    "Option Stock Call Long", "Option Stock Put Long", "Option Stock Call Short", "Option Stock Put Short",
    "Total Long Contracts", "Total Short Contracts",
]  # fmt: skip


def parse_participant_oi(raw: bytes, trade_date: date) -> pd.DataFrame:
    text = _text(raw).replace("\r\n", "\n").replace("\r", "\n")  # some files end the title line with a bare CR
    first, _, rest = text.partition("\n")
    if first.strip().lower().startswith("client type"):
        # 2014-2018 files with no title line: the date cannot be checked against the file, only the URL names it.
        rows = list(csv.reader(io.StringIO(text)))
    else:
        m = _OI_TITLE.search(first.replace('"', ""))
        rows = list(csv.reader(io.StringIO(rest)))
        if not m or len(rows) < 2:
            raise ParseError("participant OI title not recognised")
        year = m.group(3) or trade_date.year
        _require_date(_parse_day(f"{int(m.group(2)):02d}-{m.group(1)}-{year}"), trade_date, "participant OI")
        if rows[0] and rows[0][0].strip() == "Client" and len(rows[0]) == len(_OI_HEADER):
            rows.insert(0, _OI_HEADER)
    header = [_snake(c) for c in rows[0]]
    if header[0] != "client_type":
        raise ParseError("participant OI header not recognised")
    records = []
    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        rec: dict[str, object] = {"client_type": row[0].strip()}
        for name, value in zip(header[1:], row[1:], strict=False):
            rec[name] = _num(value)
        records.append(rec)
    return pd.DataFrame.from_records(records)


_INDEX_COLUMNS = {
    "Index Name": "index_name",
    "Open Index Value": "open",
    "High Index Value": "high",
    "Low Index Value": "low",
    "Closing Index Value": "close",
    "Volume": "volume",
    "Turnover (Rs. Cr.)": "turnover_cr",
    "P/E": "pe",
    "P/B": "pb",
    "Div Yield": "div_yield",
}


def parse_index_close(raw: bytes, trade_date: date) -> pd.DataFrame:
    reader = csv.DictReader(io.StringIO(_text(raw)))
    if not reader.fieldnames or "Closing Index Value" not in reader.fieldnames:
        raise ParseError("index close header not recognised")
    records = []
    for rec in reader:
        found = _parse_day(rec["Index Date"], ("%d-%m-%Y", "%d/%m/%Y"))
        if found != trade_date and found.day <= 12 and date(found.year, found.day, found.month) == trade_date:
            found = trade_date  # some April 2023 files write the date month-first ("04-06-2023" = 6 April)
        _require_date(found, trade_date, "index close")
        records.append(
            {dst: (rec[src].strip() if dst == "index_name" else _num(rec.get(src) or "")) for src, dst in _INDEX_COLUMNS.items()}
        )
    if not records:
        raise ParseError("index close has no rows")
    return pd.DataFrame.from_records(records)


_LEGACY_COLUMNS = {
    "SYMBOL": "symbol",
    "SERIES": "series",
    "OPEN": "open",
    "HIGH": "high",
    "LOW": "low",
    "CLOSE": "close",
    "LAST": "last",
    "PREVCLOSE": "prev_close",
    "TOTTRDQTY": "volume",
    "TOTTRDVAL": "turnover",
    "TOTALTRADES": "trades",
    "ISIN": "isin",
}


def parse_bhavcopy_legacy(raw: bytes, trade_date: date) -> pd.DataFrame:
    """Old CM bhavcopy ``cmDDMONYYYYbhav.csv.zip`` (1995 on). Lists every security traded that day, delisted ones
    included. TOTALTRADES and ISIN appear only in later years."""
    text = _text(_unzip_single(raw, "legacy bhavcopy"))
    reader = csv.DictReader(io.StringIO(text))
    fields = [f.strip() for f in reader.fieldnames or []]
    if fields[:2] != ["SYMBOL", "SERIES"] or "TIMESTAMP" not in fields:
        raise ParseError("legacy bhavcopy header not recognised")
    records = []
    for rec in reader:
        rec = {(k or "").strip(): (v or "").strip() for k, v in rec.items()}
        if not rec.get("SYMBOL"):
            continue
        _require_date(_parse_day(rec["TIMESTAMP"], ("%d-%b-%Y", "%d-%b-%y")), trade_date, "legacy bhavcopy")
        out: dict[str, object] = {}
        for src, dst in _LEGACY_COLUMNS.items():
            val = rec.get(src, "")
            out[dst] = val if dst in ("symbol", "series", "isin") else _num(val)
        records.append(out)
    if not records:
        raise ParseError("legacy bhavcopy has no rows")
    return pd.DataFrame.from_records(records)


_MTO_DATE = re.compile(r"T?rade Date <(\d{1,2}-[A-Za-z]{3}-\d{4})>")  # 2017-2019 files lost the T


def parse_delivery_mto(raw: bytes, trade_date: date) -> pd.DataFrame:
    """Security-wise delivery position ``MTO_DDMMYYYY.DAT``: record type 20 rows = symbol, series, traded qty,
    deliverable qty, deliverable %."""
    text = _text(raw)
    rows = list(csv.reader(io.StringIO(text)))
    m = _MTO_DATE.search(text)
    if m and "Security Wise Delivery Position" in text[:200]:
        file_day = _parse_day(m.group(1))
    elif rows and len(rows[0]) >= 3 and rows[0][0].strip() == "10" and rows[0][1].strip() == "MTO":
        # Early-2002 layout: no title lines, date in record 10, rows "20,SYMBOL,SERIES,DELIV_QTY".
        file_day = datetime.strptime(rows[0][2].strip(), "%d%m%Y").date()
    else:
        raise ParseError("MTO header not recognised")
    _require_date(file_day, trade_date, "MTO delivery")
    nan = float("nan")
    records = []
    for row in rows:
        if len(row) == 4 and row[0].strip() == "20":
            records.append(
                {"symbol": row[1].strip(), "series": row[2].strip(), "volume": nan, "deliv_qty": _num(row[3]), "deliv_per": nan}
            )
        elif len(row) >= 7 and row[0].strip() == "20":
            records.append(
                {
                    "symbol": row[2].strip(),
                    "series": row[3].strip(),
                    "volume": _num(row[4]),
                    "deliv_qty": _num(row[5]),
                    "deliv_per": _num(row[6]),
                }
            )
    if not records:
        raise ParseError("MTO file has no delivery rows")
    return pd.DataFrame.from_records(records)


_FO_INDEX_TYPES = {"IDO": "OPTIDX", "IDF": "FUTIDX", "OPTIDX": "OPTIDX", "FUTIDX": "FUTIDX"}


def _fo_row(instrument: str, symbol: str, expiry: date, strike: float, option_type: str, vals: dict[str, float]) -> dict:
    return {"instrument": instrument, "symbol": symbol.strip(), "expiry": pd.Timestamp(expiry),
            "strike": strike if instrument == "OPTIDX" else float("nan"), "option_type": option_type if instrument == "OPTIDX" else "", **vals}


_LEGACY_FO_DATES = ("%d-%b-%Y", "%d-%b-%y")  # 2012-05-14 was published with two-digit years


def parse_fo_bhavcopy_legacy(raw: bytes, trade_date: date) -> pd.DataFrame:
    """Old F&O bhavcopy ``foDDMONYYYYbhav.csv.zip`` (to 2024-07-05). No lot size; CONTRACTS is the contract count and
    VAL_INLAKH the traded value in lakh (for futures: contracts x lot x price)."""
    text = _text(_unzip_single(raw, "legacy F&O bhavcopy"))
    reader = csv.DictReader(io.StringIO(text))
    fields = [f.strip() for f in reader.fieldnames or []]
    if fields[:3] != ["INSTRUMENT", "SYMBOL", "EXPIRY_DT"] or "SETTLE_PR" not in fields:
        raise ParseError("legacy F&O bhavcopy header not recognised")
    records = []
    for rec in reader:
        rec = {(k or "").strip(): (v or "").strip() for k, v in rec.items()}
        if not rec["INSTRUMENT"] or rec["INSTRUMENT"].startswith("*"):  # footer lines such as "*Updated"
            continue
        _require_date(_parse_day(rec["TIMESTAMP"], _LEGACY_FO_DATES), trade_date, "legacy F&O bhavcopy")
        inst = _FO_INDEX_TYPES.get(rec["INSTRUMENT"])
        if inst is None:
            continue
        vals = {"open": _num(rec["OPEN"]), "high": _num(rec["HIGH"]), "low": _num(rec["LOW"]), "close": _num(rec["CLOSE"]),
                "settle": _num(rec["SETTLE_PR"]), "oi": _num(rec["OPEN_INT"]), "contracts": _num(rec["CONTRACTS"]),
                "value_lakh": _num(rec["VAL_INLAKH"]), "lot_size": float("nan"), "underlying_price": float("nan")}
        records.append(_fo_row(inst, rec["SYMBOL"], _parse_day(rec["EXPIRY_DT"], _LEGACY_FO_DATES), _num(rec["STRIKE_PR"]),
                               rec["OPTION_TYP"], vals))
    if not records:
        raise ParseError("legacy F&O bhavcopy has no index derivative rows")
    return pd.DataFrame.from_records(records)


def parse_fo_bhavcopy(raw: bytes, trade_date: date) -> pd.DataFrame:
    """UDiFF F&O bhavcopy (2024-07-08 on). Expiry is FininstrmActlXpryDt (NSE's actual expiry); lot size is
    NewBrdLotQty. TtlTradgVol / TtlTrfVal are kept as published: checked on NIFTY futures 2024-25, TtlTradgVol is a contract count
    and TtlTrfVal rupees (TtlTrfVal / (TtlTradgVol x close) = lot size)."""
    text = _text(_unzip_single(raw, "F&O bhavcopy"))
    reader = csv.DictReader(io.StringIO(text))
    fields = [f.strip() for f in reader.fieldnames or []]
    if "TradDt" not in fields or "FininstrmActlXpryDt" not in fields or "NewBrdLotQty" not in fields:
        raise ParseError("UDiFF F&O bhavcopy header not recognised")
    records = []
    for rec in reader:
        rec = {(k or "").strip(): (v or "").strip() for k, v in rec.items()}
        _require_date(_parse_day(rec["TradDt"], ("%Y-%m-%d",)), trade_date, "F&O bhavcopy")
        inst = _FO_INDEX_TYPES.get(rec["FinInstrmTp"])
        if inst is None:
            continue
        expiry = _parse_day(rec["FininstrmActlXpryDt"] or rec["XpryDt"], ("%Y-%m-%d",))
        vals = {"open": _num(rec["OpnPric"]), "high": _num(rec["HghPric"]), "low": _num(rec["LwPric"]), "close": _num(rec["ClsPric"]),
                "settle": _num(rec["SttlmPric"]), "oi": _num(rec["OpnIntrst"]), "contracts": float("nan"),
                "value_lakh": float("nan"), "lot_size": _num(rec["NewBrdLotQty"]), "underlying_price": _num(rec["UndrlygPric"]),
                "ttl_trading_vol": _num(rec["TtlTradgVol"]), "ttl_traded_value": _num(rec["TtlTrfVal"])}
        records.append(_fo_row(inst, rec["TckrSymb"], expiry, _num(rec["StrkPric"] or "0"), rec["OptnTp"], vals))
    if not records:
        raise ParseError("F&O bhavcopy has no index derivative rows")
    return pd.DataFrame.from_records(records)


# --- dataset registry --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Dataset:
    name: str
    path: str  # under BASE_URL; fields {ddmmyyyy}, {dd}, {mon} (JAN), {yyyy}, {yyyymmdd}
    parse: Callable[[bytes, date], pd.DataFrame]
    available: time  # IST time on the trade date from which rows may be used
    key: tuple[str, ...]  # unique within one trade date


_FO_KEY = ("instrument", "symbol", "expiry", "strike", "option_type")
# UDiFF replaced the old F&O bhavcopy on this date (the last legacy file is 2024-07-05)
FO_UDIFF_FROM = date(2024, 7, 8)


def fo_bhavcopy_dataset(trade_date: date) -> str:
    return "fo_bhavcopy" if trade_date >= FO_UDIFF_FROM else "fo_bhavcopy_legacy"


DATASETS: dict[str, Dataset] = {
    d.name: d
    for d in (
        Dataset("bhavcopy", "/products/content/sec_bhavdata_full_{ddmmyyyy}.csv", parse_bhavcopy, time(21, 0), ("symbol", "series")),
        Dataset("fo_ban", "/archives/fo/sec_ban/fo_secban_{ddmmyyyy}.csv", parse_fo_ban, time(8, 0), ("symbol",)),
        Dataset("participant_oi", "/content/nsccl/fao_participant_oi_{ddmmyyyy}.csv", parse_participant_oi, time(21, 0), ("client_type",)),
        Dataset("index_close", "/content/indices/ind_close_all_{ddmmyyyy}.csv", parse_index_close, time(21, 0), ("index_name",)),
        Dataset(
            "bhavcopy_legacy",
            "/content/historical/EQUITIES/{yyyy}/{mon}/cm{dd}{mon}{yyyy}bhav.csv.zip",
            parse_bhavcopy_legacy,
            time(21, 0),
            ("symbol", "series"),
        ),
        Dataset("delivery_mto", "/archives/equities/mto/MTO_{ddmmyyyy}.DAT", parse_delivery_mto, time(21, 0), ("symbol", "series")),
        Dataset("fo_bhavcopy_legacy", "/content/historical/DERIVATIVES/{yyyy}/{mon}/fo{dd}{mon}{yyyy}bhav.csv.zip",
                parse_fo_bhavcopy_legacy, time(21, 0), _FO_KEY),
        Dataset("fo_bhavcopy", "/content/fo/BhavCopy_NSE_FO_0_0_0_{yyyymmdd}_F_0000.csv.zip", parse_fo_bhavcopy, time(21, 0), _FO_KEY),
    )
}


# Files published for every session (the ban list is excluded: it is published the evening before its date).
_SESSION_DATASETS = ("bhavcopy", "bhavcopy_legacy", "delivery_mto", "index_close", "participant_oi")


def _dataset(name: str) -> Dataset:
    try:
        return DATASETS[name]
    except KeyError:
        raise ValueError(f"unknown NSE dataset {name!r}; choose from {sorted(DATASETS)}") from None


def available_at(dataset: str, trade_date: date) -> datetime:
    return datetime.combine(trade_date, _dataset(dataset).available, tzinfo=IST).astimezone(UTC)


def url_for(dataset: str, trade_date: date) -> str:
    return BASE_URL + _dataset(dataset).path.format(
        ddmmyyyy=trade_date.strftime("%d%m%Y"),
        dd=trade_date.strftime("%d"),
        mon=("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")[trade_date.month - 1],
        yyyy=trade_date.strftime("%Y"),
        yyyymmdd=trade_date.strftime("%Y%m%d"),
    )


# --- fetching and storage ----------------------------------------------------------------------------------------------


class Fetcher(Protocol):
    def get(self, url: str) -> tuple[int, bytes]: ...


SINCE_LAST_OK_MIN_DAYS = 7
SINCE_LAST_OK_MAX_DAYS = 60  # owner-approved cap (Phase 2)
HOLIDAY_404 = "404 on an NSE calendar holiday"


def _calendar_holiday(d: date) -> str | None:
    """The calendar's holiday name for a weekday with no special session, else None (dates outside its table too)."""
    from .calendar import ALL_NSE_HOLIDAYS, DEFAULT_SPECIAL_SESSIONS

    if d.weekday() >= 5 or d in DEFAULT_SPECIAL_SESSIONS:
        return None
    return ALL_NSE_HOLIDAYS.get(d)


class HttpFetcher:
    def __init__(self, timeout_s: float = 30.0) -> None:
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.timeout_s = timeout_s

    def get(self, url: str) -> tuple[int, bytes]:
        resp = self.session.get(url, timeout=self.timeout_s)
        return resp.status_code, resp.content


@dataclass(frozen=True)
class IngestResult:
    dataset: str
    trade_date: date
    status: str  # ok | no_session | not_published | error
    rows: int = 0
    sha256: str = ""
    error: str = ""


class NSEArchive:
    """Raw files under ``<root>/nse/<dataset>/raw/``, parsed rows in ``<root>/nse/<dataset>/parsed/<year>.parquet``."""

    def __init__(
        self,
        root: str | Path,
        db: Database,
        *,
        fetcher: Fetcher | None = None,
        clock: Clock | None = None,
        delay_s: float = 1.0,
        enforce_contracts: bool = False,
    ) -> None:
        self.enforce_contracts = enforce_contracts  # P6-1: the CLI turns it on; a bare archive (tests, tools) stays lenient
        self.root = Path(root)
        self.db = db
        self.fetcher = fetcher or HttpFetcher()
        self.clock = clock or RealClock()
        self.delay_s = delay_s

    def _dir(self, dataset: str) -> Path:
        _dataset(dataset)
        return ensure_within(self.root / "nse" / dataset, self.root)

    # ingest

    def ingest(self, dataset: str, trade_date: date, *, force: bool = False,
               recheck_missing: bool = False) -> IngestResult:
        ds = _dataset(dataset)
        if trade_date.weekday() >= 5 and not force:
            # Weekend: no request. Special weekend sessions (e.g. budget day) need force=True.
            return IngestResult(dataset, trade_date, "no_session")
        if not force:
            prev = self._log_row(dataset, trade_date)
            retry_holiday = recheck_missing and prev and (prev["error"] or "").startswith(HOLIDAY_404)
            if prev and prev["status"] in ("ok", "no_session") and not retry_holiday:  # final; 404s and errors retry
                return IngestResult(dataset, trade_date, prev["status"], prev["rows"], prev["sha256"], prev["error"])
        url = url_for(dataset, trade_date)
        try:
            status_code, raw = self.fetcher.get(url)
        except (requests.RequestException, OSError) as exc:  # logged, never fatal for a range
            return self._record(IngestResult(dataset, trade_date, "error", error=f"{type(exc).__name__}: {exc}"[:500]))
        finally:
            if self.delay_s:
                self.clock.sleep(self.delay_s)
        if status_code == 404:
            holiday = _calendar_holiday(trade_date)
            if holiday:  # P1-5: the calendar says no session, and NSE agrees: final (--recheck-missing asks again)
                return self._record(IngestResult(dataset, trade_date, "no_session", error=f"{HOLIDAY_404} ({holiday})"))
            return self._record(IngestResult(dataset, trade_date, "not_published"))
        if status_code != 200:
            return self._record(IngestResult(dataset, trade_date, "error", error=f"HTTP {status_code}"))
        try:
            frame = ds.parse(raw, trade_date)
        except NoSession as exc:
            return self._record(IngestResult(dataset, trade_date, "no_session", error=str(exc)))
        except (ParseError, KeyError, ValueError, IndexError, TypeError, csv.Error) as exc:
            # A bad file is logged for this date (nse-report lists it); it never stops a range.
            return self._record(IngestResult(dataset, trade_date, "error", error=f"parse: {exc}"[:500]))
        if self.enforce_contracts:
            breaches = self._contract_breaches(dataset, frame)
            if breaches:
                self._quarantine(dataset, trade_date, frame, breaches)
                return self._record(IngestResult(dataset, trade_date, "error", error=f"contract: {'; '.join(breaches)}"[:500]))
        sha = hashlib.sha256(raw).hexdigest()
        raw_path = self._dir(dataset) / "raw" / f"{trade_date.isoformat()}.csv"
        atomic_write_bytes(raw_path, raw)
        self._write_parsed(dataset, trade_date, frame)
        return self._record(IngestResult(dataset, trade_date, "ok", len(frame), sha), raw_path)

    @staticmethod
    def _contract_breaches(dataset: str, frame: pd.DataFrame) -> list[str]:
        from .contracts import CONTRACTS, check

        return check(CONTRACTS[dataset], frame)

    def _quarantine(self, dataset: str, trade_date: date, frame: pd.DataFrame, breaches: list[str]) -> None:
        """A file that breaks its contract is kept for inspection, away from the stored data (never read by anything)."""
        qdir = ensure_within(self.root / "quarantine" / dataset, self.root)
        atomic_write_text(qdir / f"{trade_date.isoformat()}.csv", frame.to_csv(index=False))
        atomic_write_text(qdir / f"{trade_date.isoformat()}.reason.txt", "\n".join(breaches) + "\n")

    def ingest_range(self, dataset: str, start: date, end: date, *, force: bool = False,
                     recheck_missing: bool = False) -> list[IngestResult]:
        """Every weekday, plus weekend special sessions the calendar knows (Budget days, Muhurat). ``force`` re-fetches
        stored dates; forcing a single weekend date fetches it too (special sessions before the calendar's range)."""
        from .calendar import NSECalendar

        special = set(NSECalendar().special_sessions)
        results = []
        for d in _days(start, end):
            weekend = d.weekday() >= 5
            if weekend and not (d in special or (force and start == end)):
                continue
            if weekend and not force:
                prev = self._log_row(dataset, d)
                if prev and prev["status"] in ("ok", "no_session"):
                    results.append(IngestResult(dataset, d, prev["status"], prev["rows"] or 0, prev["sha256"] or "", prev["error"] or ""))
                    continue
            res = self.ingest(dataset, d, force=force or weekend, recheck_missing=recheck_missing)
            logger.info("nse %s %s: %s (%d rows)%s", dataset, d, res.status, res.rows, f" {res.error}" if res.error else "")
            results.append(res)
        return results

    def _write_parsed(self, dataset: str, trade_date: date, frame: pd.DataFrame) -> None:
        frame = frame.copy()
        frame.insert(0, "trade_date", pd.Timestamp(trade_date))
        frame["available_at"] = pd.Timestamp(available_at(dataset, trade_date))
        path = self._dir(dataset) / "parsed" / f"{trade_date.year}.parquet"
        with _file_lock(path.with_suffix(".parquet.lock")):
            if path.exists():
                existing = pd.read_parquet(path)
                existing = existing[existing["trade_date"] != pd.Timestamp(trade_date)]
                frame = pd.concat([existing, frame], ignore_index=True) if not existing.empty else frame
            frame = frame.sort_values(["trade_date", *_dataset(dataset).key], kind="stable").reset_index(drop=True)
            _atomic_write_parquet(frame, path)

    def _record(self, res: IngestResult, raw_path: Path | None = None) -> IngestResult:
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO nse_ingests (dataset, trade_date, status, rows, sha256, raw_path, error, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(dataset, trade_date) DO UPDATE SET status=excluded.status, rows=excluded.rows,
                     sha256=excluded.sha256, raw_path=excluded.raw_path, error=excluded.error,
                     fetched_at=excluded.fetched_at""",
                (
                    res.dataset,
                    res.trade_date.isoformat(),
                    res.status,
                    res.rows,
                    res.sha256,
                    str(raw_path or ""),
                    res.error,
                    utc_iso(self.clock.now_utc()),
                ),
            )
        return res

    # read

    def _log_row(self, dataset: str, trade_date: date):
        with self.db.connection() as conn:
            return conn.execute(
                "SELECT * FROM nse_ingests WHERE dataset = ? AND trade_date = ?", (dataset, trade_date.isoformat())
            ).fetchone()

    def log(self, dataset: str, start: date | None = None, end: date | None = None) -> list[dict]:
        _dataset(dataset)
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM nse_ingests WHERE dataset = ? AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
                (dataset, (start or date.min).isoformat(), (end or date.max).isoformat()),
            ).fetchall()
        return [dict(r) for r in rows]

    def load(self, dataset: str, start: date, end: date, *, as_of: datetime | None = None) -> pd.DataFrame:
        """Parsed rows for trade dates in [start, end]; with ``as_of`` only rows available by then (point-in-time)."""
        frames = []
        for year in range(start.year, end.year + 1):
            path = self._dir(dataset) / "parsed" / f"{year}.parquet"
            if path.exists():
                with _file_lock(path.with_suffix(".parquet.lock")):
                    frames.append(pd.read_parquet(path))
        if not frames:
            return pd.DataFrame()
        df = pd.concat(frames, ignore_index=True)
        df = df[(df["trade_date"] >= pd.Timestamp(start)) & (df["trade_date"] <= pd.Timestamp(end))]
        if as_of is not None:
            df = df[df["available_at"] <= pd.Timestamp(as_of).tz_convert(UTC)]
        return df.reset_index(drop=True)

    def quality_report(self, dataset: str, start: date, end: date) -> dict:
        """QS-DATA-09: status counts, weekdays never attempted, errors, duplicate keys and per-row sanity violations."""
        ds = _dataset(dataset)
        log = self.log(dataset, start, end)
        counts = {s: 0 for s in ("ok", "no_session", "not_published", "error")}
        for r in log:
            counts[r["status"]] += 1
        seen = {r["trade_date"] for r in log}
        not_attempted = [d for d in _days(start, end) if d.weekday() < 5 and d.isoformat() not in seen]
        frame = self.load(dataset, start, end)
        dups = int(frame.duplicated(["trade_date", *ds.key]).sum()) if not frame.empty else 0
        return {
            "dataset": dataset,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "counts": counts,
            "not_attempted": not_attempted,
            "not_published": [r["trade_date"] for r in log if r["status"] == "not_published"],
            "errors": [{"trade_date": r["trade_date"], "error": r["error"]} for r in log if r["status"] == "error"],
            "rows": len(frame),
            "duplicates": dups,
            "violations": _violations(dataset, frame),
        }

    def since_last_ok_start(self, dataset: str, today: date, *, min_days: int = SINCE_LAST_OK_MIN_DAYS,
                            max_days: int = SINCE_LAST_OK_MAX_DAYS) -> date:
        """Fix plan P2-5: the first day of a catch-up window: the day after the newest `ok` day, but covering at least the
        last `min_days` and at most `max_days` (stored days in the window are skipped without a request)."""
        _, newest = self._ok_span(dataset)
        floor, recent = today - timedelta(days=max_days), today - timedelta(days=min_days)
        if newest is None:
            return floor
        return max(floor, min(recent, date.fromisoformat(newest) + timedelta(days=1)))

    def _ok_span(self, dataset: str) -> tuple[str | None, str | None]:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT MIN(trade_date) AS a, MAX(trade_date) AS b FROM nse_ingests WHERE dataset = ? AND status = 'ok'",
                (dataset,),
            ).fetchone()
        return row["a"], row["b"]

    def proven_sessions(self, start: date, end: date) -> set[date]:
        """Days a session file is stored for (`ok`): the market was open (the other half of `derived_holidays`)."""
        marks = ",".join("?" for _ in _SESSION_DATASETS)
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT trade_date FROM nse_ingests WHERE dataset IN ({marks}) AND status = 'ok' "  # nosec B608
                "AND trade_date BETWEEN ? AND ?", (*_SESSION_DATASETS, start.isoformat(), end.isoformat())).fetchall()
        return {date.fromisoformat(r[0]) for r in rows}

    def derived_holidays(self, start: date, end: date, *, settle_days: int = 7) -> list[date]:
        """Weekdays the archive shows the market was closed.

        Closed when any session file proves it (``no_session``: NSE served another date's file), or when at least two
        independent session files are 404 for a date at least ``settle_days`` old and none was found. A single 404
        stays unknown (it can be a file missing at source), and any file present makes the day a session.
        """
        cutoff = self.clock.now_utc().date() - timedelta(days=settle_days)
        by_day: dict[str, list[str]] = {}
        for dataset in _SESSION_DATASETS:
            first, last = self._ok_span(dataset)
            for r in self.log(dataset, start, end):
                status = r["status"]
                # A 404 before a dataset's first stored file or after its last one says nothing about the market.
                if status == "not_published" and not (first and first <= r["trade_date"] <= last):
                    continue
                by_day.setdefault(r["trade_date"], []).append(status)
        out = []
        for day, statuses in by_day.items():
            d = date.fromisoformat(day)
            if d.weekday() >= 5 or "ok" in statuses:
                continue
            if "no_session" in statuses or (statuses.count("not_published") >= 2 and d <= cutoff):
                out.append(d)
        return sorted(out)

def _violations(dataset: str, frame: pd.DataFrame, limit: int = 50) -> list[str]:
    if frame.empty:
        return []
    out: list[str] = []
    day = frame["trade_date"].dt.date.astype(str)
    if dataset in ("bhavcopy", "index_close"):
        name = frame["symbol"] if dataset == "bhavcopy" else frame["index_name"]
        bad = (frame["high"] < frame[["open", "close", "low"]].max(axis=1)) | (
            frame["low"] > frame[["open", "close", "high"]].min(axis=1)
        )
        if dataset == "bhavcopy":
            bad &= frame["series"] != "T0"  # T+0 rows carry the regular EQ close as their CLOSE_PRICE
        out += [f"{d} {n}: OHLC inconsistent" for d, n in zip(day[bad], name[bad], strict=True)]
    if dataset == "bhavcopy":
        bad = (frame["deliv_per"] < 0) | (frame["deliv_per"] > 100) | (frame["deliv_qty"] > frame["volume"])
        out += [f"{d} {n}: delivery out of range" for d, n in zip(day[bad], frame["symbol"][bad], strict=True)]
    if dataset in ("fo_bhavcopy", "fo_bhavcopy_legacy"):
        traded = frame[frame["open"] > 0]  # untraded contracts carry 0 OHLC and only a settlement price
        bad = (traded["high"] < traded[["open", "close", "low"]].max(axis=1)) | (traded["low"] > traded[["open", "close", "high"]].min(axis=1))
        rows = traded[bad]
        out += [f"{d.date()} {r.symbol} {r.instrument} {r.expiry.date()} {r.strike:g}{r.option_type}: OHLC inconsistent"
                for d, r in zip(rows["trade_date"], rows.itertuples(), strict=True)]
        late = frame[frame["expiry"] < frame["trade_date"]]
        out += [f"{d.date()} {sym}: contract listed after its expiry {e.date()}" for d, sym, e in zip(late["trade_date"], late["symbol"], late["expiry"], strict=True)]
    if dataset == "participant_oi":
        tot = frame[frame["client_type"] == "TOTAL"]
        for col in [c for c in frame.columns if c.endswith("_long") and c.replace("_long", "_short") in frame.columns]:
            short = col.replace("_long", "_short")
            for d, lo, sh in zip(tot["trade_date"].dt.date, tot[col], tot[short], strict=True):
                if lo != sh:
                    out.append(f"{d} TOTAL {col} {lo:g} != {short} {sh:g}")
    return out[:limit]


def _days(start: date, end: date) -> Iterator[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)
