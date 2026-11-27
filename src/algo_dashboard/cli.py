"""Command-line interface: `algod <command>`.

Commands:
  fetch-history   Pull daily bars from Dhan into the local parquet store
  collect-bars    Append recent minute bars (run daily to build history)
  backtest        Run a strategy backtest and print the metrics report
  compare         Rank all strategies on the same data (selection protocol)
  walkforward     Train/test stability report for one strategy
  run             Paper or live trading loop from a JSON scenario config
  demo            Generate synthetic data and run the comparison (no creds)
  instruments     Refresh the instrument master CSV for a segment
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, timedelta

import pandas as pd

from .backtest.compare import compare as compare_strategies
from .backtest.compare import walk_forward
from .backtest.costs import CostModel
from .backtest.engine import BacktestEngine
from .config import Settings
from .data.dhan_client import DhanClient
from .data.instruments import InstrumentMaster
from .data.store import BarStore
from .types import Instrument, Segment

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("algod")


def _client(settings: Settings) -> DhanClient:
    if not settings.has_dhan_credentials:
        sys.exit("Missing DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN — copy .env.example to .env and fill it in.")
    return DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)


def _symbol_specs(args) -> list[tuple[str, str]]:
    """Parse symbol specs into (symbol, security_id) pairs.

    Accepted forms per symbol: "SYM" (needs --security-id, single symbol only),
    "SYM:SECURITY_ID", or "SYM=SECURITY_ID". CR-13: one --security-id must not
    silently be reused across distinct symbols.
    """
    pairs: list[tuple[str, str]] = []
    for token in args.symbols:
        for sep in (":", "="):
            if sep in token:
                sym, _, sec = token.partition(sep)
                pairs.append((sym.strip(), sec.strip()))
                break
        else:
            pairs.append((token.strip(), ""))
    missing = [s for s, sec in pairs if not sec]
    if missing:
        if getattr(args, "security_id", None):
            if len(pairs) == 1:
                pairs[0] = (pairs[0][0], args.security_id)
            else:
                sys.exit(
                    f"one --security-id cannot cover multiple symbols {missing}. "
                    f"Use SYMBOL:SECURITY_ID pairs (e.g. TCS:11536 HDFCBANK:1333)."
                )
        else:
            sys.exit(f"missing security ids for {missing}; use SYMBOL:SECURITY_ID or --security-id (single symbol)")
    return pairs


def cmd_fetch_history(args, settings: Settings) -> None:
    client = _client(settings)
    store = BarStore(settings.data_dir)
    to = args.to or date.today().isoformat()
    from_ = args.from_
    for symbol, security_id in _symbol_specs(args):
        frame = client.historical_daily(
            security_id=security_id,
            exchange_segment=args.segment,
            instrument=args.instrument,
            from_date=from_,
            to_date=to,
        )
        if frame.empty:
            logger.warning("no daily bars for %s", symbol)
            continue
        store.save(symbol, frame, "daily")
        logger.info("saved %s: %d daily bars (%s .. %s)", symbol, len(frame), frame.index[0], frame.index[-1])


def cmd_collect_bars(args, settings: Settings) -> None:
    """Persist the rolling 5-day minute window from Dhan every day."""
    client = _client(settings)
    store = BarStore(settings.data_dir)
    to = date.today().isoformat()
    from_ = (date.today() - timedelta(days=INTRADAY_WINDOW_DAYS)).isoformat()
    for symbol, security_id in _symbol_specs(args):
        frame = client.intraday_minute(
            security_id=security_id,
            exchange_segment=args.segment,
            instrument=args.instrument,
            from_date=from_,
            to_date=to,
            interval=args.interval,
        )
        if frame.empty:
            logger.warning("no minute bars for %s", symbol)
            continue
        merged = store.append(symbol, frame, f"{args.interval}m")
        logger.info("appended %s: window %d bars, store now %d bars", symbol, len(frame), len(merged))


INTRADAY_WINDOW_DAYS = 7  # calendar days covering the 5 trading-day API window


def cmd_backtest(args, settings: Settings) -> None:
    from .strategies import STRATEGIES

    store = BarStore(settings.data_dir)
    symbols = args.symbols
    data = store.load_many(symbols, "daily" if args.timeframe == "daily" else args.timeframe, args.from_, args.to)
    missing = [s for s in symbols if s not in data]
    if missing:
        sys.exit(f"no bars in store for: {missing}. Run `algod fetch-history` first.")
    if args.strategy not in STRATEGIES:
        sys.exit(f"unknown strategy {args.strategy}; choices: {list(STRATEGIES)}")

    from .strategies import STRATEGIES, STRATEGY_TIMEFRAME

    instruments = _default_instruments(
        list(data), args.lot_size, args.margin_pct, segment=args.segment, instrument_type=args.instrument
    )

    cls = STRATEGIES[args.strategy]
    if cls.__name__ in ("MomentumBasket", "SqueezeBreakout"):
        strategy = cls(symbols)
    else:
        strategy = cls(symbols[0])

    allow_overnight = STRATEGY_TIMEFRAME.get(args.strategy) == "daily"
    risk = _backtest_risk_factory(instruments, args.capital, allow_overnight=allow_overnight)()
    engine = BacktestEngine(
        instruments=instruments,
        cost_model=CostModel(slippage_pct=args.slippage_bps / 10_000),
        starting_capital=args.capital,
        risk=risk,
    )
    result = engine.run(strategy, data)

    print(f"\n=== {args.strategy} backtest ===")
    print(json.dumps(result.summary(), indent=2))
    if not result.trades.empty:
        out = settings.data_dir / "backtests" / f"{args.strategy}-{date.today().isoformat()}"
        out.parent.mkdir(parents=True, exist_ok=True)
        result.trades.to_csv(f"{out}-trades.csv", index=False)
        result.equity.to_frame().to_csv(f"{out}-equity.csv")
        # CR-14: metrics persist alongside the CSVs so the dashboard can serve them
        from pathlib import Path

        Path(f"{out}-summary.json").write_text(json.dumps(result.summary(), indent=2))
        print(f"\ntrades -> {out}-trades.csv")


def _build_strategy(strategy_key: str, symbols: list[str]):
    """Build a strategy instance from the sX-* key with default configs."""
    from .scenario import RunScenario, SymbolSpec, build_strategy

    scenario = RunScenario(strategy=strategy_key, symbols=[SymbolSpec(symbol=s) for s in symbols])
    return build_strategy(scenario)


def _compare_frame(data, instruments, args) -> pd.DataFrame:
    from .strategies import STRATEGIES, STRATEGY_TIMEFRAME

    wanted = args.strategy or list(STRATEGIES)
    is_daily = args.timeframe == "daily"
    compatible = [k for k in wanted if (STRATEGY_TIMEFRAME[k] == "daily") == is_daily]
    skipped = [k for k in wanted if k not in compatible]
    if skipped:
        logger.warning(
            "skipping %s — %s strategies are incompatible with timeframe=%s (run them separately)",
            skipped, [STRATEGY_TIMEFRAME[k] for k in skipped], args.timeframe,
        )
    if not compatible:
        sys.exit(f"no strategies compatible with timeframe={args.timeframe}: {wanted}")
    factories = {}
    for key in compatible:
        if key not in STRATEGIES:
            sys.exit(f"unknown strategy {key}; choices: {sorted(STRATEGIES)}")
        factories[key] = (lambda k=key: _build_strategy(k, list(data)))
    return compare_strategies(
        factories, data, instruments,
        cost_model=CostModel(slippage_pct=args.slippage_bps / 10_000),
        capital=args.capital,
        risk_factory=_backtest_risk_factory(instruments, args.capital, allow_overnight=is_daily),
    )


def cmd_compare(args, settings: Settings) -> None:
    store = BarStore(settings.data_dir)
    data = store.load_many(args.symbols, args.timeframe, args.from_, args.to)
    missing = [s for s in args.symbols if s not in data]
    if missing:
        sys.exit(f"no bars in store for: {missing}. Run `algod fetch-history` or `algod demo` first.")
    instruments = _default_instruments(
        list(data), args.lot_size, args.margin_pct, segment=args.segment, instrument_type=args.instrument
    )
    frame = _compare_frame(data, instruments, args)
    print(f"\n=== strategy comparison ({args.timeframe} bars, capital ₹{args.capital:,.0f}) ===")
    print(frame.to_string(index=False))
    out = settings.data_dir / "backtests" / f"comparison-{date.today().isoformat()}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(out, index=False)
    print(f"\nsaved -> {out}")


def cmd_walkforward(args, settings: Settings) -> None:
    store = BarStore(settings.data_dir)
    data = store.load_many(args.symbols, args.timeframe)
    missing = [s for s in args.symbols if s not in data]
    if missing:
        sys.exit(f"no bars in store for: {missing}")
    train = tuple(args.train.split(":"))
    test = tuple(args.test.split(":"))
    if len(train) != 2 or len(test) != 2:
        sys.exit("use --train 2022-01-01:2023-12-31 --test 2024-01-01:2025-06-30")
    from .strategies import STRATEGY_TIMEFRAME

    instruments = _default_instruments(
        list(data), args.lot_size, args.margin_pct, segment=args.segment, instrument_type=args.instrument
    )
    report = walk_forward(
        lambda: _build_strategy(args.strategy, list(data)),
        data, instruments, train, test,
        cost_model=CostModel(slippage_pct=args.slippage_bps / 10_000),
        capital=args.capital,
        risk_factory=_backtest_risk_factory(
            instruments, args.capital, allow_overnight=(STRATEGY_TIMEFRAME.get(args.strategy) == "daily")
        ),
    )
    print(f"\n=== walk-forward: {args.strategy} ===")
    print(json.dumps(report, indent=2))


def cmd_run(args, settings: Settings) -> None:
    from .execution.journal import TradeJournal
    from .execution.notify import Notifier
    from .execution.paper import PaperBroker
    from .execution.risk import RiskLimits, RiskManager
    from .execution.runner import LoopConfig, TradingLoop
    from .scenario import build_strategy, load_scenario

    scenario = load_scenario(args.config)
    mode = args.mode or scenario.mode
    strategy = build_strategy(scenario)
    instruments = scenario.instruments()

    # resolve missing security IDs from the instrument master (offline cache)
    master = InstrumentMaster(settings.data_dir / "instruments")
    for spec in scenario.symbols:
        if spec.security_id:
            continue
        found = _safe_find(master, spec.symbol, spec.segment)
        if found:
            instruments[spec.symbol] = found
            logger.info("resolved %s -> securityId=%s lot=%d", spec.symbol, found.security_id, found.lot_size)
        else:
            sys.exit(
                f"no securityId for {spec.symbol}. Fill it in the config, or run "
                f"`algod instruments --segment {spec.segment}` first."
            )

    cost_model = CostModel(slippage_pct=scenario.slippage_bps / 10_000)
    journal = TradeJournal(settings.data_dir / "journal")
    notifier = Notifier.from_env()

    if mode == "live":
        if not settings.has_dhan_credentials:
            sys.exit("live mode requires DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN in .env")
        from .execution.dhan_live import DhanBroker

        broker = DhanBroker(settings.dhan_client_id, settings.dhan_access_token, instruments=instruments)
        feed = _dhan_feed(settings, scenario, instruments)
    else:
        if not settings.has_dhan_credentials and not args.demo_feed:
            sys.exit(
                "paper mode polls live Dhan data and needs credentials in .env. "
                "For an offline dry-run use `algod demo` or pass --demo-feed."
            )
        broker = PaperBroker(
            starting_capital=scenario.capital,
            cost_model=cost_model,
            margin_rates={s.symbol: s.margin_pct for s in scenario.symbols},
        )
        feed = _dhan_feed(settings, scenario, instruments) if settings.has_dhan_credentials else _demo_feed(
            BarStore(settings.data_dir), scenario
        )

    defaults = RiskLimits()
    risk = RiskManager(
        RiskLimits(
            max_loss_per_day_inr=(
                scenario.max_loss_per_day_inr
                if scenario.max_loss_per_day_inr is not None
                else defaults.max_loss_per_day_inr
            ),
            max_positions=(
                scenario.max_positions if scenario.max_positions is not None else defaults.max_positions
            ),
            max_notional_per_trade=(
                scenario.max_notional_per_trade
                if scenario.max_notional_per_trade is not None
                else defaults.max_notional_per_trade
            ),
            max_order_qty=(
                scenario.max_order_qty if scenario.max_order_qty is not None else defaults.max_order_qty
            ),
            entry_start=scenario.entry_start,
            entry_end=scenario.entry_end,
            square_off=scenario.square_off,
            # swing strategies (S3/S5) hold CNC/MARGIN overnight by design
            allow_overnight=scenario.allow_overnight,
        )
    )
    loop = TradingLoop(
        strategy=strategy,
        broker=broker,
        feed=feed,
        instruments=instruments,
        config=LoopConfig(
            strategy_name=scenario.strategy,
            mode=mode,
            timeframe=scenario.timeframe,
            poll_seconds=scenario.poll_seconds,
            bar_interval_min=scenario.bar_interval_min,
            square_off=scenario.square_off,
            entry_start=scenario.entry_start,
            entry_end=scenario.entry_end,
            max_iterations=args.iterations,
        ),
        cost_model=cost_model,
        starting_capital=scenario.capital,
        risk=risk,
        journal=journal,
        notifier=notifier,
    )
    logger.info("starting %s loop in %s mode | symbols=%s", scenario.strategy, mode, scenario.names())
    loop.run()
    logger.info("done. journal -> %s/journal/", settings.data_dir)


def _dhan_feed(settings: Settings, scenario, instruments):
    from .execution.feed import DhanQuoteFeed

    client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
    return DhanQuoteFeed(client, instruments)


def _demo_feed(store: BarStore, scenario):
    """Offline feed that walks the last prices of stored bars (dry-run)."""
    from .execution.feed import FakeQuoteFeed

    prices = {}
    history = {}
    for sym in scenario.names():
        for tf in (f"{scenario.bar_interval_min}m", "5m", "daily"):
            frame = store.load(sym, tf)
            if frame is not None and not frame.empty:
                prices[sym] = float(frame["close"].iloc[-1])
                history[sym] = frame
                break
    if not prices:
        sys.exit("no stored bars for the scenario symbols — run `algod demo` or fetch-history first")
    return FakeQuoteFeed(prices, history)


def _safe_find(master: InstrumentMaster, symbol: str, segment: str):
    try:
        return master.find(symbol, segment)
    except FileNotFoundError:
        return None


def _default_instruments(
    symbols: list[str],
    lot_size: int = 1,
    margin_pct: float = 1.0,
    segment: str = "NSE_EQ",
    instrument_type: str = "EQUITY",
) -> dict:
    seg = Segment(segment)
    return {
        s: Instrument(str(i), s, seg, instrument_type, lot_size=lot_size, margin_pct=margin_pct)
        for i, s in enumerate(symbols, start=1)
    }


def _backtest_risk_factory(instruments: dict[str, Instrument], capital: float, allow_overnight: bool = False):
    """Build a per-run RiskManager factory aligned with live risk limits and instrument margins."""
    from datetime import time as dtime

    from .execution.risk import RiskLimits, RiskManager

    min_margin = min((i.margin_pct for i in instruments.values()), default=1.0)
    max_notional = max(250_000.0, capital / max(min_margin, 1e-6))
    max_positions = max(5, len(instruments))

    def _factory() -> RiskManager:
        return RiskManager(
            RiskLimits(
                max_positions=max_positions,
                max_notional_per_trade=max_notional,
                entry_start=dtime(9, 15),
                entry_end=dtime(15, 0),
                allow_overnight=allow_overnight,
            )
        )

    return _factory


def cmd_validate(args, settings: Settings) -> None:
    """Out-of-sample validation: regimes + walk-forward on real data in the store."""
    from datetime import date as _date

    from .backtest.validate import validation_report

    store = BarStore(settings.data_dir)
    data = store.load_many(args.symbols, args.timeframe)
    missing = [s for s in args.symbols if s not in data]
    if missing:
        sys.exit(f"no bars in store for: {missing}. Run `algod fetch-history` first (real data required).")
    bench = store.load(args.benchmark, args.timeframe)
    if bench is None:
        sys.exit(f"benchmark {args.benchmark} not in store — fetch it too.")
    if "DEMO-" in "".join(args.symbols) or "DEMO-" in args.benchmark:
        sys.exit("validation requires REAL data — demo/synthetic bars cannot validate an edge.")

    uni = None
    if args.universe:
        from .data.universe import PointInTimeUniverse

        uni = PointInTimeUniverse(args.universe)
        start, end = data[args.symbols[0]].index[0].date(), data[args.symbols[0]].index[-1].date()
        keep = uni.members_over(start, end)
        data = {s: f for s, f in data.items() if s in keep}
        logger.info("universe filter: %d of %d symbols valid over the sample", len(data), len(args.symbols))

    train = tuple(args.train.split(":"))
    test = tuple(args.test.split(":"))
    from .strategies import STRATEGY_TIMEFRAME

    instruments = _default_instruments(
        list(data), args.lot_size, args.margin_pct, segment=args.segment, instrument_type=args.instrument
    )
    report = validation_report(
        lambda: _build_strategy(args.strategy, list(data)),
        data, instruments, bench, train, test,
        cost_model=CostModel(slippage_pct=args.slippage_bps / 10_000),
        capital=args.capital,
        risk_factory=_backtest_risk_factory(
            instruments, args.capital, allow_overnight=(STRATEGY_TIMEFRAME.get(args.strategy) == "daily")
        ),
        universe=uni,
    )
    print(f"\n=== validation report: {args.strategy} ===")
    print(json.dumps(report, indent=2, default=str))
    out = settings.data_dir / "backtests" / f"validation-{args.strategy}-{_date.today().isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str))
    print(f"\nsaved -> {out}")


def cmd_demo(args, settings: Settings) -> None:
    from .demo import DEMO_DAILY_SYMBOLS, DEMO_INTRADAY_SYMBOLS, populate

    store = BarStore(settings.data_dir)
    counts = populate(store, seed=args.seed)
    print("generated synthetic bars:", counts)

    # index strategies trade 1-lot futures-sized quantities: 12% margin, lot 75/35
    instruments = _default_instruments(DEMO_DAILY_SYMBOLS + DEMO_INTRADAY_SYMBOLS)
    for sym in DEMO_INTRADAY_SYMBOLS:
        inst = instruments[sym]
        instruments[sym] = Instrument(
            inst.security_id, sym, Segment.IDX_I, "FUTIDX",
            lot_size=75 if "NIFTY" in sym and "BANK" not in sym else 35,
            margin_pct=0.12,
        )
    daily_data = store.load_many(DEMO_DAILY_SYMBOLS, "daily")
    intraday_data = store.load_many(DEMO_INTRADAY_SYMBOLS, "5m")

    rows = []
    from .strategies import STRATEGIES

    for key in STRATEGIES:
        use_intraday = key in ("s1-orb", "s2-vwap", "s4-gap")
        data = intraday_data if use_intraday else daily_data
        frame = _compare_frame(data, {s: instruments[s] for s in data},
                               argparse.Namespace(strategy=[key], slippage_bps=5.0, capital=args.capital,
                                                  timeframe="5m" if use_intraday else "daily"))
        rows.append(frame.iloc[0].to_dict())

    ranked = pd.DataFrame(rows).sort_values("score", ascending=False).reset_index(drop=True)
    print("\n=== demo comparison on synthetic data (NOT real market results) ===")
    print(ranked.to_string(index=False))


def cmd_instruments(args, settings: Settings) -> None:
    master = InstrumentMaster(settings.data_dir / "instruments")
    if not settings.has_dhan_credentials:
        sys.exit("need Dhan credentials to refresh the instrument master")
    frame = master.refresh(args.segment, settings.dhan_access_token, settings.dhan_client_id)
    print(f"cached {len(frame)} instruments for {args.segment} -> {settings.data_dir}/instruments/{args.segment}.csv")


def _add_instrument_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--lot-size", type=int, default=1, help="instrument lot size (F&O)")
    p.add_argument("--margin-pct", type=float, default=1.0, help="capital fraction per notional (0.12 for index futures)")
    p.add_argument("--segment", default="NSE_EQ", choices=["NSE_EQ", "NSE_FNO", "IDX_I"], help="exchange segment")
    p.add_argument(
        "--instrument", default="EQUITY", choices=["EQUITY", "FUTIDX", "OPTIDX", "FUTSTK", "OPTSTK"],
        help="instrument type for cost model",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="algod", description="Indian market algo toolkit")
    sub = parser.add_subparsers(dest="command", required=True)

    common = {
        "symbols": {"nargs": "+", "help": "symbol labels to store data under"},
        "security-id": {"help": "Dhan securityId"},
        "segment": {"default": "NSE_EQ", "help": "NSE_EQ | NSE_FNO | IDX_I"},
        "instrument": {"default": "EQUITY", "help": "EQUITY | FUTIDX | OPTIDX | FUTSTK | OPTSTK"},
    }

    p = sub.add_parser("fetch-history", help="fetch daily bars into the parquet store")
    for name, kw in common.items():
        p.add_argument(f"--{name}", **kw)
    p.add_argument("--from", dest="from_", default="2022-01-01")
    p.add_argument("--to", default=None)
    p.set_defaults(func=cmd_fetch_history)

    p = sub.add_parser("collect-bars", help="append the rolling minute-bar window (run daily)")
    for name, kw in common.items():
        p.add_argument(f"--{name}", **kw)
    p.add_argument("--interval", type=int, default=5, choices=[1, 5, 15, 25, 60])
    p.set_defaults(func=cmd_collect_bars)

    p = sub.add_parser("backtest", help="run a backtest from stored bars")
    p.add_argument("--strategy", required=True, help="s1-orb | s2-vwap | s3-momentum | s4-gap | s5-squeeze")
    p.add_argument("--symbols", nargs="+", required=True)
    p.add_argument("--from", dest="from_", default=None)
    p.add_argument("--to", default=None)
    p.add_argument("--timeframe", default="daily")
    p.add_argument("--capital", type=float, default=300_000)
    p.add_argument("--slippage-bps", type=float, default=5.0)
    _add_instrument_flags(p)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("compare", help="rank all strategies on the same data (selection protocol)")
    p.add_argument("--symbols", nargs="+", required=True)
    p.add_argument("--strategy", nargs="*", default=None, help="subset of strategy ids (default: all)")
    p.add_argument("--from", dest="from_", default=None)
    p.add_argument("--to", default=None)
    p.add_argument("--timeframe", default="daily")
    p.add_argument("--capital", type=float, default=300_000)
    p.add_argument("--slippage-bps", type=float, default=5.0)
    _add_instrument_flags(p)
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("walkforward", help="train/test stability report for one strategy")
    p.add_argument("--strategy", required=True)
    p.add_argument("--symbols", nargs="+", required=True)
    p.add_argument("--train", required=True, help="e.g. 2022-01-01:2023-12-31")
    p.add_argument("--test", required=True, help="e.g. 2024-01-01:2025-06-30")
    p.add_argument("--timeframe", default="daily")
    p.add_argument("--capital", type=float, default=300_000)
    p.add_argument("--slippage-bps", type=float, default=5.0)
    _add_instrument_flags(p)
    p.set_defaults(func=cmd_walkforward)

    p = sub.add_parser("validate", help="pre-deployment report: regimes + walk-forward on real data")
    p.add_argument("--strategy", required=True)
    p.add_argument("--symbols", nargs="+", required=True)
    p.add_argument("--benchmark", default="NIFTY", help="regime-labelling benchmark symbol in store")
    p.add_argument("--train", required=True)
    p.add_argument("--test", required=True)
    p.add_argument("--universe", default=None, help="point-in-time universe CSV (symbol,valid_from,valid_to)")
    p.add_argument("--timeframe", default="daily")
    p.add_argument("--capital", type=float, default=300_000)
    p.add_argument("--slippage-bps", type=float, default=5.0)
    _add_instrument_flags(p)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("run", help="paper or live trading loop from a JSON scenario config")
    p.add_argument("--config", required=True, help="path to config/sX-*.json")
    p.add_argument("--mode", choices=["paper", "live"], default=None, help="override the config mode")
    p.add_argument("--iterations", type=int, default=None, help="bounded loop for dry-runs")
    p.add_argument("--demo-feed", action="store_true", help="offline feed from stored bars (no creds)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("demo", help="generate synthetic data and run the comparison (no creds needed)")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--capital", type=float, default=300_000)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("instruments", help="refresh the instrument master")
    p.add_argument("--segment", default="NSE_FNO")
    p.set_defaults(func=cmd_instruments)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    settings = Settings.load()
    args.func(args, settings)


if __name__ == "__main__":
    main()
