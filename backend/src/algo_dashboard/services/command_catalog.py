"""M33.1: the allow-list of `algod` commands the dashboard may start (F6 → COMMANDS), and the `make` recipes.

Each command's form fields come from the `algod` argparse tree (as `cli/docgen.py` does), so the UI cannot drift from
the CLI; the facts the parser does not know (group, source, typical duration, what runs it automatically, locks, market
hours, Dhan token, risk) are written down here. Every `algod` subcommand is either in `CATALOG` or in `EXCLUDED` with the
reason (a pytest checks both against the parser)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from functools import cache
from typing import Any

GROUPS = ("Dhan", "NSE & universes", "F&O", "Checks", "Backup & jobs")

#: argparse dests that hold a YYYY-MM-DD date
DATE_DESTS = frozenset({"from_", "to", "as_of"})

#: integer bounds the parser does not state (field -> (min, max)); every other int is 0..10,000,000
INT_RANGES: dict[str, dict[str, tuple[int, int]]] = {
    "data-sync": {"workers": (1, 4), "backfill_cap": (0, 2000)},
    "bars-backfill": {"workers": (1, 8)},
    "data-runs": {"limit": (1, 500)},
    "backup": {"keep": (1, 365), "retention": (1, 3650)},
    "nse-layout": {"year": (1990, 2100)},
    "nse-fetch": {"days": (1, 20000), "max_days": (1, 20000)},
}


@dataclass(frozen=True)
class ArgField:
    """One form field = one argparse action of the command."""

    name: str  # argparse dest; the key the API takes
    flag: str | None  # "--from"; None for a positional
    kind: str  # str | int | float | bool | date | choice
    help: str = ""
    choices: list[str] | None = None
    default: Any = None
    required: bool = False
    multiple: bool = False  # nargs + / *
    min: float | None = None
    max: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "flag": self.flag, "kind": self.kind, "help": self.help, "choices": self.choices,
                "default": self.default, "required": self.required, "multiple": self.multiple,
                "positional": self.flag is None, "min": self.min, "max": self.max}


@dataclass(frozen=True)
class Meta:
    group: str
    source: str  # Dhan | NSE | local
    duration: str  # typical, as a person would say it
    automated: str = ""  # "nightly 22:00 (step 3)", "morning check 08:00", "" = manual only
    needs_token: bool = False
    lock: str | None = None  # bulk = the Dhan bulk-fetch lock; nightly = the nightly lock
    read_only: bool = False  # reads local data only: allowed while the nightly runs
    market_hours: bool = False
    market_hours_when: dict[str, frozenset[str]] | None = None  # only for these field values
    risk: str = "safe"  # safe | confirm (typed confirmation, audited)
    risk_when: dict[str, frozenset[str]] | None = None  # confirm only for these field values


@dataclass(frozen=True)
class CommandSpec:
    name: str
    help: str
    args: tuple[ArgField, ...]
    group: str
    source: str
    duration: str
    automated: str
    needs_token: bool
    lock: str | None
    read_only: bool
    market_hours: bool
    market_hours_when: dict[str, frozenset[str]] | None
    risk: str
    risk_when: dict[str, frozenset[str]] | None
    dry_run: bool

    def field(self, name: str) -> ArgField:
        return next(f for f in self.args if f.name == name)

    @staticmethod
    def _matches(when: dict[str, frozenset[str]] | None, fields: dict[str, Any]) -> bool:
        if when is None:
            return True
        return any(str(fields.get(k)) in vals for k, vals in when.items())

    def is_risky(self, fields: dict[str, Any]) -> bool:
        return self.risk == "confirm" and self._matches(self.risk_when, fields)

    def needs_market(self, fields: dict[str, Any]) -> bool:
        return self.market_hours and self._matches(self.market_hours_when, fields)

    def to_dict(self) -> dict[str, Any]:
        when = lambda w: {k: sorted(v) for k, v in w.items()} if w else None
        return {"name": self.name, "help": self.help, "group": self.group, "source": self.source,
                "duration": self.duration, "automated": self.automated, "needs_token": self.needs_token,
                "lock": self.lock, "read_only": self.read_only, "market_hours": self.market_hours,
                "market_hours_when": when(self.market_hours_when), "risk": self.risk, "risk_when": when(self.risk_when),
                "dry_run": self.dry_run, "args": [f.to_dict() for f in self.args]}


_D, _N, _F, _C, _B = GROUPS
_NIGHTLY = "nightly 22:00"

META: dict[str, Meta] = {
    # Dhan
    "instruments": Meta(_D, "Dhan", "~10 s", f"{_NIGHTLY} (steps 1–2)"),
    "data-sync": Meta(_D, "Dhan", "minutes to ~1 h", f"{_NIGHTLY} (step 4, --once)", needs_token=True, lock="bulk"),
    "fetch-history": Meta(_D, "Dhan", "minutes", needs_token=True, lock="bulk"),
    "bars-backfill": Meta(_D, "Dhan", "hours", needs_token=True, lock="bulk"),
    "data-catalog": Meta(_D, "local", "~1 min"),
    "data-freeze-legacy": Meta(_D, "local", "minutes", risk="confirm"),
    "dhan-probe": Meta(_D, "Dhan", "~5 min", needs_token=True, market_hours=True,
                       market_hours_when={"step": frozenset({"session"})}),
    "margins-import": Meta(_D, "Dhan", "~10 s", f"{_NIGHTLY} (step 9)"),
    "dhan-ids": Meta(_D, "local", "~2 s", read_only=True),
    # NSE & universes
    "nse-fetch": Meta(_N, "NSE", "minutes (full history ~10 h)", f"{_NIGHTLY} (step 3, --since-last-ok)"),
    "nse-layout": Meta(_N, "local", "minutes", risk="confirm",
                       risk_when={"action": frozenset({"migrate", "finalize", "compact"})}),
    "nse-prices": Meta(_N, "NSE", "~1 min", f"{_NIGHTLY} (step 5)"),
    "constituents-snapshot": Meta(_N, "NSE", "~5 s"),
    "constituents-scan": Meta(_N, "NSE", "minutes (since 2005 ~6 h)", f"{_NIGHTLY} (step 6)"),
    "constituents-extract": Meta(_N, "local", "~30 s"),
    "constituents-apply": Meta(_N, "local", "~2 s", risk="confirm"),
    "constituents-check": Meta(_N, "local", "~5 s", read_only=True),
    "constituents-build": Meta(_N, "local", "~10 s", f"{_NIGHTLY} (steps 7–8)"),
    "universe-lock": Meta(_N, "local", "~1 s", risk="confirm"),
    # F&O
    "fno-backfill": Meta(_F, "Dhan", "hours (daily request cap)", needs_token=True, lock="bulk"),
    "option-spreads": Meta(_F, "Dhan", "~20 min", needs_token=True, market_hours=True),
    "margin-sample": Meta(_F, "Dhan", "~2 min", needs_token=True, market_hours=True),
    "fut-continuous": Meta(_F, "local", "~1 min"),
    "fo-reference-check": Meta(_F, "local", "~1 min", read_only=True),
    "fno-expiry-check": Meta(_F, "local", "~1 min", read_only=True),
    "fno-coverage": Meta(_F, "local", "~2 min", read_only=True),
    # Checks
    "data-status": Meta(_C, "local", "~30 s", read_only=True),
    "data-health": Meta(_C, "local", "~10 s", "morning check 08:00 (--alert)", read_only=True),
    "data-audit": Meta(_C, "local", "~5 min", f"{_NIGHTLY} (step 12)", read_only=True),
    "data-reconcile": Meta(_C, "local", "~30 s", f"{_NIGHTLY} (step 11)", read_only=True),
    "data-verify": Meta(_C, "local", "minutes", read_only=True),
    "data-runs": Meta(_C, "local", "~1 s", read_only=True),
    "data-report": Meta(_C, "local", "~30 s", read_only=True),
    "nse-report": Meta(_C, "local", "~10 s", read_only=True),
    "nse-holidays": Meta(_C, "local", "~10 s", read_only=True),
    "index-close-check": Meta(_C, "local", "~10 s", read_only=True),
    # Backup & jobs
    "nightly": Meta(_B, "local", "~10 min when caught up", "daily 22:00 Mon–Fri", lock="nightly"),
    "backup": Meta(_B, "local", "~1 min (--data: minutes)", f"{_NIGHTLY} (step 10, --data)"),
    "preflight": Meta(_B, "Dhan", "~5 s", needs_token=True, read_only=True),
    "generate-launchd": Meta(_B, "local", "~1 s", risk="confirm"),
}

_NOT_DATA = "not a data command: it has its own screen"
EXCLUDED: dict[str, str] = {
    "db-init": "migrates the database under the running server; the server already migrates it at start",
    "signal-test": f"{_NOT_DATA} (F12 research)",
    "strategy-test": f"{_NOT_DATA} (F12 research)",
    "signal-accept": f"{_NOT_DATA} (F12 research)",
    "library": f"{_NOT_DATA} (F13 library)",
    "new-strategy": f"{_NOT_DATA} (F2 strategies)",
    "report": f"{_NOT_DATA} (F7 reports)",
    "eod-report": f"{_NOT_DATA}; launchd runs it at 15:40",
}

#: not `algod` commands, listed so the dashboard can say why they are missing
NOT_RUNNABLE: dict[str, str] = {
    "sudo pmset": "needs root",
    "db-shell": "interactive",
    "launchctl load/unload com.algod.api": "would stop the server that issued it",
}


def _kind(cmd: str, a: argparse.Action) -> str:
    if a.nargs == 0:
        return "bool"
    if a.type is int:
        return "int"
    if a.type is float:
        return "float"
    if a.dest in DATE_DESTS:
        return "date"
    if a.choices:
        return "choice"
    return "str"


def _json_default(v: Any) -> Any:
    if v in (None, argparse.SUPPRESS, False):
        return None
    if isinstance(v, (list, tuple)):
        return [x for x in v]
    return v


def _fields(cmd: str, parser: argparse.ArgumentParser) -> tuple[ArgField, ...]:
    out = []
    for a in parser._actions:
        if isinstance(a, argparse._HelpAction):
            continue
        kind = _kind(cmd, a)
        lo = hi = None
        if kind == "int":
            lo, hi = INT_RANGES.get(cmd, {}).get(a.dest, (0, 10_000_000))
        elif kind == "float":
            lo, hi = 0.0, 1_000_000.0
        out.append(ArgField(
            name=a.dest, flag=max(a.option_strings, key=len) if a.option_strings else None, kind=kind,
            help=" ".join((a.help or "").replace("%%", "%").split()), choices=[str(c) for c in a.choices] if a.choices else None,
            default=_json_default(a.default), required=bool(a.required), multiple=a.nargs in ("+", "*"), min=lo, max=hi))
    return tuple(out)


def _subparsers() -> tuple[dict[str, argparse.ArgumentParser], dict[str, str]]:
    from ..cli import build_parser

    root = build_parser()
    sp = next(a for a in root._actions if isinstance(a, argparse._SubParsersAction))
    return dict(sp.choices), {c.dest: c.help or "" for c in sp._choices_actions}


@cache
def _build() -> dict[str, CommandSpec]:
    parsers, helps = _subparsers()
    out = {}
    for name, m in META.items():
        args = _fields(name, parsers[name])
        out[name] = CommandSpec(
            name=name, help=helps.get(name, ""), args=args, group=m.group, source=m.source, duration=m.duration,
            automated=m.automated, needs_token=m.needs_token, lock=m.lock, read_only=m.read_only,
            market_hours=m.market_hours, market_hours_when=m.market_hours_when, risk=m.risk, risk_when=m.risk_when,
            dry_run=any(f.name == "dry_run" for f in args))
    return out


def catalog() -> dict[str, CommandSpec]:
    """name -> CommandSpec, built from the parser once (lazily: the CLI package imports most of the app)."""
    return _build()


def __getattr__(name: str):  # PEP 562: `command_catalog.CATALOG`
    if name == "CATALOG":
        return _build()
    raise AttributeError(name)



# ---- recipes (the `make data-*` targets) -----------------------------------------------------------------------------

@dataclass(frozen=True)
class Step:
    command: str
    fields: dict[str, Any] = field(default_factory=dict)  # "{today}" / "{tomorrow}" are filled in at run time
    when_file: str | None = None  # run only when this file (relative to the data dir) exists

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.command, "fields": self.fields, "when_file": self.when_file}


@dataclass(frozen=True)
class Recipe:
    name: str
    help: str
    duration: str
    steps: tuple[Step, ...]
    report: str | None = None  # copy the run log to data/reports/<report> (data-check)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "help": self.help, "duration": self.duration, "report": self.report,
                "steps": [s.to_dict() for s in self.steps],
                "risky": any(catalog()[s.command].is_risky(s.fields) for s in self.steps)}


_T, _TM = "{today}", "{tomorrow}"


def _nse(ds: str, start: str, end: str = _T) -> Step:
    return Step("nse-fetch", {"datasets": [ds], "from_": start, "to": end})


_DATA_NSE = (
    _nse("index_close", "2012-06-01"), _nse("participant_oi", "2012-01-01"), _nse("bhavcopy", "2019-10-01"),
    _nse("delivery_mto", "2002-01-01"), _nse("fo_ban", "2008-01-01", _TM), _nse("bhavcopy_legacy", "1995-01-01", "2024-07-05"),
    _nse("fo_bhavcopy_legacy", "2011-01-01", "2024-07-05"), _nse("fo_bhavcopy", "2024-07-08"),
    Step("fut-continuous", {"underlying": "NIFTY"}),
)
_DATA_DHAN = (
    Step("instruments", {"segment": "NSE_EQ"}),
    Step("data-sync", {"once": True, "backfill_cap": 1100, "timeframes": "daily,5m"}),
    Step("nse-prices"),
)
_DATA_RELEASES = (Step("constituents-scan", {"from_": "2005-01-01", "to": _T}),)
_DATA_CHECK = (
    Step("data-status"),
    Step("nse-holidays", {"from_": "2001-01-01", "to": _T}),
    Step("index-close-check", {"symbol": "NIFTY", "from_": "2012-06-01", "to": _T}),
    Step("index-close-check", {"symbol": "BANKNIFTY", "index": ["Nifty Bank", "CNX Bank", "Bank Nifty"],
                               "from_": "2012-06-01", "to": _T}),
    Step("fut-continuous", {"underlying": "NIFTY"}),
    Step("constituents-check", {"index": "nifty50", "file": "changes.csv"}),
)
_CORR = "nse/constituents/nifty500/corrections.csv"

RECIPES: dict[str, Recipe] = {r.name: r for r in (
    Recipe("data-update", "Top up everything for the last week (= the nightly job)", "~10 min", (Step("nightly"),)),
    Recipe("data-nse", "NSE archives, full history from 1995 (resumes where it stopped)", "~10 h", _DATA_NSE),
    Recipe("data-dhan", "Dhan prices via data-sync: indices + NIFTY 500, daily + 5-min, cap 1100; then nse-prices",
           "~1 h", _DATA_DHAN),
    Recipe("data-releases", "NSE Indices press releases since 2005 (index membership changes)", "~6 h", _DATA_RELEASES),
    Recipe("data-check", "Every check; the log becomes data/reports/data-check-<today>.txt", "~5 min", _DATA_CHECK,
           report="data-check-{today}.txt"),
    Recipe("data-fno", "F&O bhavcopies since 2021-12 and the F&O reference / expiry / coverage checks", "~1 h", (
        _nse("fo_bhavcopy_legacy", "2021-12-01", "2024-07-05"), _nse("fo_bhavcopy", "2024-07-08"),
        Step("fo-reference-check", {"underlying": ["NIFTY", "BANKNIFTY"], "from_": "2021-12-01", "to": _T,
                                    "expiry_days": True}),
        Step("fno-expiry-check", {"underlying": "NIFTY", "from_": "2021-12-01", "to": _T}),
        Step("fno-expiry-check", {"underlying": "BANKNIFTY", "from_": "2021-12-01", "to": _T}),
        Step("fno-coverage", {"underlying": "NIFTY"}),
        Step("fno-coverage", {"underlying": "BANKNIFTY"}),
    )),
    Recipe("data-universe", "NIFTY 500 / NIFTY 50 snapshots, change logs and the NIFTY 50 point-in-time universe",
           "~5 min", (
               Step("instruments", {"segment": "NSE_EQ"}),
               Step("constituents-snapshot", {"index": "nifty500"}),
               Step("dhan-ids", {"index": "nifty500"}),
               Step("constituents-extract", {"index": "nifty500", "names": ["Nifty 500", "CNX 500", "S&P CNX 500"]}),
               Step("constituents-check", {"index": "nifty500"}),
               Step("constituents-apply", {"index": "nifty500"}, when_file=_CORR),
               Step("constituents-check", {"index": "nifty500", "file": "changes.csv"}, when_file=_CORR),
               Step("constituents-snapshot", {"index": "nifty50"}),
               Step("constituents-extract", {"index": "nifty50", "names": ["Nifty 50", "CNX Nifty", "S&P CNX Nifty"]}),
               Step("constituents-apply", {"index": "nifty50"}),
               Step("constituents-check", {"index": "nifty50", "file": "changes.csv"}),
               Step("constituents-build", {"index": "nifty50", "from_": "2011-03-01"}),
           )),
    Recipe("data-everything", "data-nse, data-dhan, data-releases and data-check in order", "~17 h",
           _DATA_NSE + _DATA_DHAN + _DATA_RELEASES + _DATA_CHECK, report=None),
)}
