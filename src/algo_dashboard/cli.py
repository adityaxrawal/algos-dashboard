"""Command-line interface: `algod <command>`.

Commands:
  fetch-history   Pull daily bars from Dhan into the local parquet store
  collect-bars    Append recent minute bars (run daily to build history)
  import-csv      Import external CSV/Parquet OHLCV bars into BarStore
  backtest        Run a strategy backtest and print the metrics report
  compare         Rank all strategies on the same data (selection protocol)
  walkforward     Train/test stability report for one strategy
  validate        Run full walk-forward, regime, and cost/param stress validation
  run             Paper or live trading loop from a JSON scenario config
  demo            Generate synthetic data and run the comparison (no creds)
  instruments     Refresh the instrument master CSV for a segment
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
from datetime import date, timedelta

import pandas as pd

from .backtest.compare import compare as compare_strategies
from .backtest.compare import walk_forward
from .backtest.costs import CostModel
from .backtest.engine import BacktestEngine
from .config import Settings
from .data.ban_list import FnOBanList
from .data.dhan_client import DhanClient
from .data.instruments import InstrumentMaster
from .data.store import BarStore
from .errors import AppError, sanitize_text
from .logging_setup import configure_logging
from .types import Instrument, Segment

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
    tf = getattr(args, "timeframe", "daily") or "daily"
    oi = bool(getattr(args, "oi", False))
    for symbol, security_id in _symbol_specs(args):
        if tf == "daily":
            frame = client.historical_daily(
                security_id=security_id,
                exchange_segment=args.segment,
                instrument=args.instrument,
                from_date=from_,
                to_date=to,
                oi=oi,
            )
            if frame.empty:
                logger.warning("no daily bars for %s", symbol)
                continue
            store.save(symbol, frame, "daily", source="dhan")
            logger.info("saved %s: %d daily bars (%s .. %s)", symbol, len(frame), frame.index[0], frame.index[-1])
        else:
            if not (tf.endswith("m") and tf[:-1].isdigit()):
                sys.exit(f"invalid timeframe {tf!r}; expected 'daily' or '1m'|'5m'|'15m'|'25m'|'60m'")
            interval = int(tf[:-1])
            frame = client.intraday_minute(
                security_id=security_id,
                exchange_segment=args.segment,
                instrument=args.instrument,
                from_date=from_,
                to_date=to,
                interval=interval,
                oi=oi,
            )
            if frame.empty:
                logger.warning("no %s bars for %s", tf, symbol)
                continue
            merged = store.append(symbol, frame, tf, source="dhan")
            logger.info("saved %s (%s): fetched %d bars, store total %d bars", symbol, tf, len(frame), len(merged))


def cmd_collect_bars(args, settings: Settings) -> None:
    """Persist recent minute bars from Dhan (chunked automatically if > 90 days)."""
    client = _client(settings)
    store = BarStore(settings.data_dir)
    days = int(getattr(args, "days", INTRADAY_WINDOW_DAYS) or INTRADAY_WINDOW_DAYS)
    to = date.today().isoformat()
    from_ = (date.today() - timedelta(days=days)).isoformat()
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
        merged = store.append(symbol, frame, f"{args.interval}m", source="dhan")
        logger.info("appended %s: window %d bars, store now %d bars", symbol, len(frame), len(merged))


INTRADAY_WINDOW_DAYS = 7  # calendar days covering the 5 trading-day API window


def _load_cli_scenario(args, settings: Settings):
    """Resolve optional --config scenario, events calendar, and symbol/instrument list."""
    from pathlib import Path

    from .data.events import load_events
    from .scenario import load_scenario

    scenario = load_scenario(args.config) if getattr(args, "config", None) else None
    events_path = getattr(args, "events_csv", None)
    if events_path is None:
        default_events = Path("config/events.csv")
        events_path = str(default_events) if default_events.exists() else None
    events = set(scenario.event_days) if scenario is not None else set()
    if events_path:
        events |= load_events(events_path)

    symbols = list(args.symbols) if getattr(args, "symbols", None) else (scenario.names() if scenario else [])
    if not symbols:
        sys.exit("provide --symbols or --config with a non-empty symbols list")

    strategy_key = getattr(args, "strategy", None) or (scenario.strategy if scenario else None)
    capital = (
        float(args.capital)
        if getattr(args, "capital", None) is not None
        else (scenario.capital if scenario else 1_000_000.0)
    )
    slippage_bps = (
        float(args.slippage_bps)
        if getattr(args, "slippage_bps", None) is not None
        else (scenario.slippage_bps if scenario else 5.0)
    )
    timeframe = getattr(args, "timeframe", None)
    if timeframe is None:
        if scenario is not None:
            timeframe = "daily" if scenario.timeframe == "daily" else f"{scenario.bar_interval_min}m"
        else:
            timeframe = "daily"

    if scenario is not None and not getattr(args, "symbols", None):
        instruments = scenario.instruments()
    else:
        base = scenario.instruments() if scenario is not None else {}
        fallback = _default_instruments(
            symbols,
            getattr(args, "lot_size", 1),
            getattr(args, "margin_pct", 1.0),
            segment=getattr(args, "segment", "NSE_EQ"),
            instrument_type=getattr(args, "instrument", "EQUITY"),
        )
        instruments = {s: base.get(s, fallback[s]) for s in symbols}

    bench_sym = getattr(args, "benchmark", None) or (
        str(scenario.params.get("benchmark")) if scenario and scenario.params.get("benchmark") else ""
    )
    return {
        "scenario": scenario,
        "strategy": strategy_key,
        "symbols": symbols,
        "instruments": instruments,
        "capital": capital,
        "slippage_bps": slippage_bps,
        "timeframe": timeframe,
        "events": events,
        "benchmark_symbol": bench_sym or "NIFTY",
        "benchmark_requested": bool(getattr(args, "benchmark", None) or (scenario and scenario.params.get("benchmark"))),
    }


def _load_benchmark(store: BarStore, timeframe: str, bench_sym: str, data: dict[str, pd.DataFrame],
                    from_=None, to=None) -> pd.DataFrame | None:
    if bench_sym in data:
        return data[bench_sym]
    tf = "daily" if timeframe == "daily" else timeframe
    frame = store.load(bench_sym, tf)
    if frame is None and tf != "daily":
        frame = store.load(bench_sym, "daily")
    if frame is not None and not frame.empty and (from_ or to):
        frame = frame.loc[from_:to]
    return frame


def cmd_backtest(args, settings: Settings) -> None:
    from pathlib import Path

    from .strategies import STRATEGIES, STRATEGY_TIMEFRAME

    resolved = _load_cli_scenario(args, settings)
    strategy_key = resolved["strategy"]
    if not strategy_key or strategy_key not in STRATEGIES:
        sys.exit(f"unknown strategy {strategy_key}; choices: {list(STRATEGIES)}")

    store = BarStore(settings.data_dir)
    symbols = resolved["symbols"]
    tf = "daily" if resolved["timeframe"] == "daily" else resolved["timeframe"]
    data = store.load_many(symbols, tf, args.from_, args.to)
    missing = [s for s in symbols if s not in data]
    if missing:
        sys.exit(f"no bars in store for: {missing}. Run `algod fetch-history` first.")

    instruments = {s: resolved["instruments"][s] for s in data}
    strategy = _build_strategy(
        strategy_key, list(data), scenario=resolved["scenario"], events=resolved["events"]
    )
    bench_sym = resolved["benchmark_symbol"]
    bench = _load_benchmark(store, tf, bench_sym, data, args.from_, args.to)

    scenario = resolved["scenario"]
    summary: dict
    is_modelled = False
    if strategy_key == "s1-orb":
        # ORB runs through the flag-pinning ORB runner (own analytics/CAGR)
        from datetime import time as _time

        from .orb.backtest import ORBRunConfig, run_backtest
        from .orb.data import expected_roll_dates
        from .orb.strategy import build_orb_config

        orb_params = dict(scenario.params if scenario is not None else {})
        if orb_params.get("slippage_bps") is not None and "fill_slippage_bps" not in orb_params:
            orb_params["fill_slippage_bps"] = orb_params["slippage_bps"]
        orb_cfg = build_orb_config(orb_params, resolved["events"] or set())
        vehicle = (
            "option"
            if any(inst.instrument_type.upper().startswith("OPT") for inst in instruments.values())
            else "future"
        )
        run = run_backtest(
            ORBRunConfig(
                symbols=list(data),
                vehicle=vehicle,
                capital=resolved["capital"],
                orb=orb_cfg,
                max_loss_per_day_inr=float(getattr(scenario, "max_loss_per_day_inr", 0.0) or 0.0),
                max_loss_per_week_inr=float(getattr(scenario, "max_loss_per_week_inr", 0.0) or 0.0),
                max_loss_per_trade_inr=float(getattr(scenario, "max_loss_per_trade_inr", 0.0) or 0.0),
                max_positions=int(getattr(scenario, "max_positions", 0) or 3),
                risk_entry_start=getattr(scenario, "entry_start", _time(9, 20)),
                risk_entry_end=getattr(scenario, "entry_end", _time(14, 45)),
                roll_dates={
                    s: expected_roll_dates(s, sorted({ts.date() for ts in data[s].index})) for s in data
                },
                benchmark_symbol=bench_sym if bench is not None and not bench.empty else None,
            ),
            data,
            instruments,
        )
        result = run.result
        summary = run.report
        is_modelled = bool(run.is_modelled)
    else:
        allow_overnight = (
            scenario.allow_overnight
            if scenario is not None
            else (STRATEGY_TIMEFRAME.get(strategy_key) == "daily")
        )
        risk = _backtest_risk_factory(
            instruments, allow_overnight=allow_overnight,
            ban_loader=FnOBanList(settings.data_dir / "ban_list").load_for_date,
        )()
        engine = BacktestEngine(
            instruments=instruments,
            cost_model=CostModel(slippage_pct=resolved["slippage_bps"] / 10_000),
            starting_capital=resolved["capital"],
            risk=risk,
            # max-hold is a swing-strategy (daily) safety cap; intraday strategies
            # square off within the session and must not be bar-capped
            enforce_max_hold=(tf == "daily"),
            force_intraday_squareoff=True,
        )
        result = engine.run(strategy, data, benchmark=bench, benchmark_symbol=bench_sym)
        summary = result.summary()

    is_syn = any(s.startswith("DEMO-") for s in symbols)
    print(f"\n=== {strategy_key} backtest ({'SYNTHETIC' if is_syn else 'REAL'}) ===")
    print(json.dumps(summary, indent=2, default=str))
    if any(result.skipped_trades.values()) or result.rejected_count:
        print(f"diagnostics: skipped={result.skipped_trades} rejected={result.rejected_count}")
    if not result.trades.empty:
        from .backtest.repro import save_backtest_run
        from .db import Database

        out = settings.data_dir / "backtests" / f"{strategy_key}-{date.today().isoformat()}"
        out.parent.mkdir(parents=True, exist_ok=True)
        result.trades.to_csv(f"{out}-trades.csv", index=False)
        result.equity.to_frame().to_csv(f"{out}-equity.csv")
        Path(f"{out}-summary.json").write_text(json.dumps(summary, indent=2, default=str))

        db = Database(settings.data_dir / "algo.db")
        manifest = save_backtest_run(
            strategy=strategy_key,
            result=result,
            metrics=summary,
            config={
                "strategy": strategy_key,
                "symbols": symbols,
                "timeframe": tf,
                "capital": resolved["capital"],
                "slippage_bps": resolved["slippage_bps"],
                "params": scenario.params if scenario is not None else {},
            },
            data=data,
            timeframe=tf,
            data_dir=settings.data_dir,
            db=db,
            config_id=str(args.config) if getattr(args, "config", None) else None,
            is_synthetic=is_syn,
            is_modelled=is_modelled,
        )
        run_id = manifest["run_id"]
        print(f"\nrun_id -> {run_id}")
        print(f"trades -> {out}-trades.csv")


def _build_strategy(strategy_key: str, symbols: list[str], scenario=None, events: set | None = None):
    """Build a strategy instance from an sX-* key, honoring scenario params and events."""
    from .scenario import RunScenario, SymbolSpec, build_strategy

    if scenario is not None and scenario.strategy == strategy_key:
        sc = RunScenario(
            strategy=scenario.strategy,
            symbols=[SymbolSpec(symbol=s) for s in symbols],
            params=dict(scenario.params),
            event_days=set(scenario.event_days) | (events or set()),
        )
        return build_strategy(sc)

    sc = RunScenario(
        strategy=strategy_key,
        symbols=[SymbolSpec(symbol=s) for s in symbols],
        event_days=set(events or set()),
    )
    return build_strategy(sc)


def _compare_frame(data, instruments, args, benchmark: pd.DataFrame | None = None,
                   benchmark_symbol: str = "NIFTY", events: set | None = None,
                   scenario=None, ban_loader=None) -> pd.DataFrame:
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
        factories[key] = (
            lambda k=key: _build_strategy(k, list(data), scenario=scenario, events=events)
        )
    return compare_strategies(
        factories, data, instruments,
        cost_model=CostModel(slippage_pct=args.slippage_bps / 10_000),
        capital=args.capital,
        risk_factory=_backtest_risk_factory(
            instruments, allow_overnight=is_daily, ban_loader=ban_loader,
        ),
        benchmark=benchmark,
        benchmark_symbol=benchmark_symbol,
    )


def cmd_compare(args, settings: Settings) -> None:
    resolved = _load_cli_scenario(args, settings)
    store = BarStore(settings.data_dir)
    symbols = resolved["symbols"]
    tf = resolved["timeframe"]
    data = store.load_many(symbols, tf, args.from_, args.to)
    missing = [s for s in symbols if s not in data]
    if missing:
        sys.exit(f"no bars in store for: {missing}. Run `algod fetch-history` or `algod demo` first.")
    instruments = {s: resolved["instruments"][s] for s in data}
    bench_sym = resolved["benchmark_symbol"]
    bench = _load_benchmark(store, tf, bench_sym, data, args.from_, args.to)
    cmp_args = argparse.Namespace(
        strategy=args.strategy,
        slippage_bps=resolved["slippage_bps"],
        capital=resolved["capital"],
        timeframe=tf,
    )
    frame = _compare_frame(
        data, instruments, cmp_args, benchmark=bench, benchmark_symbol=bench_sym,
        events=resolved["events"], scenario=resolved["scenario"],
        ban_loader=FnOBanList(settings.data_dir / "ban_list").load_for_date,
    )
    print(f"\n=== strategy comparison ({tf} bars, capital ₹{resolved['capital']:,.0f}) ===")
    print(frame.to_string(index=False))
    out = settings.data_dir / "backtests" / f"comparison-{date.today().isoformat()}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(out, index=False)
    print(f"\nsaved -> {out}")


def cmd_walkforward(args, settings: Settings) -> None:
    resolved = _load_cli_scenario(args, settings)
    strategy_key = resolved["strategy"]
    if not strategy_key:
        sys.exit("provide --strategy or --config")
    store = BarStore(settings.data_dir)
    symbols = resolved["symbols"]
    tf = resolved["timeframe"]
    data = store.load_many(symbols, tf)
    missing = [s for s in symbols if s not in data]
    if missing:
        sys.exit(f"no bars in store for: {missing}")
    from datetime import date as _date

    train = tuple(args.train.split(":"))
    test = tuple(args.test.split(":"))
    for label, pair in (("--train", train), ("--test", test)):
        if len(pair) != 2:
            sys.exit(f"{label} must be START:END (YYYY-MM-DD:YYYY-MM-DD)")
        try:
            d_start = _date.fromisoformat(pair[0])
            d_end = _date.fromisoformat(pair[1])
        except ValueError:
            sys.exit(f"{label} dates must be YYYY-MM-DD, got {pair!r}")
        if d_start >= d_end:
            sys.exit(f"{label} start must be before end: {pair[0]} >= {pair[1]}")
    test = tuple(args.test.split(":"))
    if len(train) != 2 or len(test) != 2:
        sys.exit("use --train 2022-01-01:2023-12-31 --test 2024-01-01:2025-06-30")
    from .strategies import STRATEGY_TIMEFRAME

    instruments = {s: resolved["instruments"][s] for s in data}
    bench_sym = resolved["benchmark_symbol"]
    bench = _load_benchmark(store, tf, bench_sym, data)
    scenario = resolved["scenario"]
    allow_overnight = (
        scenario.allow_overnight
        if scenario is not None
        else (STRATEGY_TIMEFRAME.get(strategy_key) == "daily")
    )
    report = walk_forward(
        lambda: _build_strategy(strategy_key, list(data), scenario=scenario, events=resolved["events"]),
        data, instruments, train, test,
        cost_model=CostModel(slippage_pct=resolved["slippage_bps"] / 10_000),
        capital=resolved["capital"],
        risk_factory=_backtest_risk_factory(
            instruments, allow_overnight=allow_overnight,
            ban_loader=FnOBanList(settings.data_dir / "ban_list").load_for_date,
        ),
        benchmark=bench,
        benchmark_symbol=bench_sym,
    )
    print(f"\n=== walk-forward: {strategy_key} ===")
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
    if mode == "live" and not settings.live_trading_enabled:
        sys.exit("live mode is disabled: set LIVE_TRADING_ENABLED=true in .env")
    strategy = build_strategy(scenario)
    instruments = scenario.instruments()

    # resolve missing security IDs (or non-tradable IDX_I specs) from the instrument master
    master = InstrumentMaster(settings.data_dir / "instruments")
    for spec in scenario.symbols:
        needs_resolve = (not spec.security_id) or (spec.segment == "IDX_I" and spec.instrument != "INDEX")
        if not needs_resolve:
            continue
        target_seg = "NSE_FNO" if spec.segment == "IDX_I" else spec.segment
        found = _safe_find(master, spec.symbol, target_seg, instrument_type=spec.instrument)
        if found:
            instruments[spec.symbol] = Instrument(
                security_id=found.security_id,
                symbol=spec.symbol,
                segment=found.segment,
                instrument_type=found.instrument_type,
                lot_size=found.lot_size or spec.lot_size,
                margin_pct=spec.margin_pct,
                tick_size=found.tick_size,
            )
            logger.info("resolved %s -> securityId=%s lot=%d", spec.symbol, found.security_id, found.lot_size)
        elif mode == "live" or settings.has_dhan_credentials:
            sys.exit(
                f"no securityId for {spec.symbol}. Fill it in the config, or run "
                f"`algod instruments --segment {target_seg}` first."
            )
        else:
            logger.warning(
                "no cached %s contract for %s; using synthetic paper id %s (--demo-feed)",
                target_seg, spec.symbol, instruments[spec.symbol].security_id,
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
            max_loss_per_week_inr=(
                scenario.max_loss_per_week_inr
                if scenario.max_loss_per_week_inr is not None
                else defaults.max_loss_per_week_inr
            ),
            max_loss_per_trade_inr=(
                scenario.max_loss_per_trade_inr
                or round(float(scenario.params.get("risk_per_trade_pct") or 0.03) * scenario.capital, 2)
            ),
            max_positions=(
                scenario.max_positions if scenario.max_positions is not None else defaults.max_positions
            ),
            entry_start=scenario.entry_start,
            entry_end=scenario.entry_end,
            square_off=scenario.square_off,
            # swing strategies (S3/S5) hold CNC/MARGIN overnight by design
            allow_overnight=bool(scenario.allow_overnight or scenario.params.get("hold_to_target")),
        ),
        ban_loader=FnOBanList(settings.data_dir / "ban_list").load_for_date,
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
    def _handle_signal(signum, _frame) -> None:
        logger.warning("Received signal %s; requesting graceful loop stop", signum)
        loop.request_stop()

    prev_sigint = signal.getsignal(signal.SIGINT)
    prev_sigterm = signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)
        logger.info("starting %s loop in %s mode | symbols=%s", scenario.strategy, mode, scenario.names())
        loop.run()
    finally:
        signal.signal(signal.SIGINT, prev_sigint)
        signal.signal(signal.SIGTERM, prev_sigterm)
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


def _safe_find(master: InstrumentMaster, symbol: str, segment: str, instrument_type: str | None = None):
    try:
        return master.find(symbol, segment, instrument_type=instrument_type)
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


def _backtest_risk_factory(instruments: dict[str, Instrument], allow_overnight: bool = False, ban_loader=None):
    """Build a per-run RiskManager factory aligned with live risk limits and instrument margins."""
    from datetime import time as dtime

    from .execution.risk import RiskLimits, RiskManager

    max_positions = max(5, len(instruments))

    def _factory() -> RiskManager:
        return RiskManager(
            RiskLimits(
                max_positions=max_positions,
                entry_start=dtime(9, 15),
                entry_end=dtime(15, 0),
                allow_overnight=allow_overnight,
            ),
            ban_loader=ban_loader,
        )

    return _factory


def cmd_validate(args, settings: Settings) -> None:
    """Out-of-sample validation: regimes + walk-forward + deployment gate on real data in the store."""
    from datetime import date as _date

    from .backtest.validate import full_validation_report

    resolved = _load_cli_scenario(args, settings)
    strategy_key = resolved["strategy"]
    if not strategy_key:
        sys.exit("provide --strategy or --config")
    symbols = resolved["symbols"]
    tf = resolved["timeframe"]
    bench_sym = resolved["benchmark_symbol"]

    store = BarStore(settings.data_dir)
    data = store.load_many(symbols, tf)
    missing = [s for s in symbols if s not in data]
    if missing:
        sys.exit(f"no bars in store for: {missing}. Run `algod fetch-history` first (real data required).")
    bench = store.load(bench_sym, tf)
    if bench is None:
        sys.exit(f"benchmark {bench_sym} not in store — fetch it too.")
    if "DEMO-" in "".join(symbols) or "DEMO-" in bench_sym:
        sys.exit("validation requires REAL data — demo/synthetic bars cannot validate an edge.")

    uni = None
    if args.universe:
        from .data.universe import PointInTimeUniverse

        uni = PointInTimeUniverse(args.universe)
        start, end = data[symbols[0]].index[0].date(), data[symbols[0]].index[-1].date()
        keep = uni.members_over(start, end)
        data = {s: f for s, f in data.items() if s in keep}
        logger.info("universe filter: %d of %d symbols valid over the sample", len(data), len(symbols))

    train = tuple(args.train.split(":"))
    test = tuple(args.test.split(":"))
    for label, pair in (("--train", train), ("--test", test)):
        if len(pair) != 2:
            sys.exit(f"{label} must be START:END (YYYY-MM-DD:YYYY-MM-DD)")
        try:
            d_start = _date.fromisoformat(pair[0])
            d_end = _date.fromisoformat(pair[1])
        except ValueError:
            sys.exit(f"{label} dates must be YYYY-MM-DD, got {pair!r}")
        if d_start >= d_end:
            sys.exit(f"{label} start must be before end: {pair[0]} >= {pair[1]}")
    from .strategies import STRATEGY_TIMEFRAME

    instruments = {s: resolved["instruments"][s] for s in data}
    scenario = resolved["scenario"]
    allow_overnight = (
        scenario.allow_overnight
        if scenario is not None
        else (STRATEGY_TIMEFRAME.get(strategy_key) == "daily")
    )
    report = full_validation_report(
        lambda: _build_strategy(strategy_key, list(data), scenario=scenario, events=resolved["events"]),
        data, instruments, bench, train, test,
        cost_model=CostModel(slippage_pct=resolved["slippage_bps"] / 10_000),
        capital=resolved["capital"],
        risk_factory=_backtest_risk_factory(
            instruments, allow_overnight=allow_overnight,
            ban_loader=FnOBanList(settings.data_dir / "ban_list").load_for_date,
        ),
        universe=uni,
        benchmark_symbol=bench_sym,
    )
    print(f"\n=== validation report: {strategy_key} ===")
    print(json.dumps(report, indent=2, default=str))
    out = settings.data_dir / "backtests" / f"validation-{strategy_key}-{_date.today().isoformat()}.json"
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
            inst.security_id, sym, Segment.NSE_FNO, "FUTIDX",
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
    frame = master.refresh(args.segment, settings.dhan_access_token, settings.dhan_client_id, base_url=settings.api_base)
    print(f"cached {len(frame)} instruments for {args.segment} -> {settings.data_dir}/instruments/{args.segment}.csv")


def cmd_data_report(args, settings: Settings) -> None:
    store = BarStore(settings.data_dir)
    symbols = args.symbols if args.symbols else None
    reports = store.quality_report(symbols=symbols, timeframe=args.timeframe, as_of_date=date.today())
    payload = [r.as_dict() for r in reports]
    print(json.dumps(payload, indent=2))


def cmd_db_init(args, settings: Settings) -> None:
    from .db import Database, current_schema_version

    db = Database(settings.data_dir / "algo.db")
    with db.connection() as conn:
        ver = current_schema_version(conn)
    print(json.dumps({"db": str(settings.data_dir / "algo.db"), "schema_version": ver, "journal_mode": "WAL"}, indent=2))


def cmd_preflight(args, settings: Settings) -> None:
    from .ops import run_live_preflight

    rep = run_live_preflight(settings, require_static_ip=not args.skip_ip_check)
    print(json.dumps(rep.as_dict(), indent=2))
    if not rep.passed:
        sys.exit(1)


def cmd_promotion_check(args, settings: Settings) -> None:
    from .execution.journal import TradeJournal
    from .ops import evaluate_paper_promotion

    rep = evaluate_paper_promotion(
        TradeJournal(settings.data_dir / "journal"),
        args.strategy,
        backtest_expectancy_inr=args.bt_expectancy,
    )
    print(json.dumps(rep, indent=2))
    if not rep["passed"]:
        sys.exit(1)


def cmd_backup(args, settings: Settings) -> None:
    from pathlib import Path as _Path

    from .ops import create_backup, verify_backup_restore

    snap = create_backup(
        settings.data_dir,
        _Path("config"),
        backup_root=_Path(args.target) if args.target else None,
        retention=args.retention,
    )
    out = {"backup": snap}
    if args.restore_check:
        out["restore_check"] = verify_backup_restore(_Path(snap["snapshot_dir"]))
    print(json.dumps(out, indent=2))
    if args.restore_check and not out["restore_check"]["passed"]:
        sys.exit(1)


def cmd_eod_report(args, settings: Settings) -> None:
    from .ops import run_daily_maintenance

    rep = run_daily_maintenance(settings, flush_alerts=args.flush_alerts)
    print(json.dumps(rep, indent=2))


def cmd_generate_launchd(args, settings: Settings) -> None:
    from pathlib import Path as _Path

    from .ops import install_launchd_plists

    written = install_launchd_plists(
        repo_dir=_Path.cwd(),
        target_dir=_Path(args.out_dir) if args.out_dir else None,
    )
    print(json.dumps({"written": [str(p) for p in written]}, indent=2))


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

    p = sub.add_parser("fetch-history", help="fetch daily or intraday bars into the parquet store")
    for name, kw in common.items():
        p.add_argument(f"--{name}", **kw)
    p.add_argument("--from", dest="from_", default="2022-01-01")
    p.add_argument("--to", default=None)
    p.add_argument("--timeframe", default="daily", help="daily | 1m | 5m | 15m | 25m | 60m")
    p.add_argument("--oi", action="store_true", help="include open interest")
    p.set_defaults(func=cmd_fetch_history)

    p = sub.add_parser("collect-bars", help="append recent minute bars (chunked automatically)")
    for name, kw in common.items():
        p.add_argument(f"--{name}", **kw)
    p.add_argument("--interval", type=int, default=5, choices=[1, 5, 15, 25, 60])
    p.add_argument("--days", type=int, default=7, help="lookback calendar days (up to 5 years)")
    p.set_defaults(func=cmd_collect_bars)

    p = sub.add_parser("backtest", help="run a backtest from stored bars")
    p.add_argument("--config", default=None, help="optional JSON scenario config (e.g. config/s3-momentum.json)")
    p.add_argument("--strategy", default=None, help="s1-orb | s2-vwap | s3-momentum | s4-gap | s5-squeeze")
    p.add_argument("--symbols", nargs="+", default=None)
    p.add_argument("--benchmark", default=None, help="optional benchmark symbol for regime/alpha/beta")
    p.add_argument("--events-csv", default=None, help="macro events CSV (defaults to config/events.csv)")
    p.add_argument("--from", dest="from_", default=None)
    p.add_argument("--to", default=None)
    p.add_argument("--timeframe", default=None)
    p.add_argument("--capital", type=float, default=None)
    p.add_argument("--slippage-bps", type=float, default=None)
    _add_instrument_flags(p)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("compare", help="rank all strategies on the same data (selection protocol)")
    p.add_argument("--config", default=None, help="optional JSON scenario config")
    p.add_argument("--symbols", nargs="+", default=None)
    p.add_argument("--strategy", nargs="*", default=None, help="subset of strategy ids (default: all)")
    p.add_argument("--benchmark", default=None, help="optional benchmark symbol for alpha/beta")
    p.add_argument("--events-csv", default=None, help="macro events CSV (defaults to config/events.csv)")
    p.add_argument("--from", dest="from_", default=None)
    p.add_argument("--to", default=None)
    p.add_argument("--timeframe", default=None)
    p.add_argument("--capital", type=float, default=None)
    p.add_argument("--slippage-bps", type=float, default=None)
    _add_instrument_flags(p)
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("walkforward", help="train/test stability report for one strategy")
    p.add_argument("--config", default=None, help="optional JSON scenario config")
    p.add_argument("--strategy", default=None)
    p.add_argument("--symbols", nargs="+", default=None)
    p.add_argument("--benchmark", default=None, help="optional benchmark symbol for alpha/beta")
    p.add_argument("--events-csv", default=None, help="macro events CSV (defaults to config/events.csv)")
    p.add_argument("--train", required=True, help="e.g. 2022-01-01:2023-12-31")
    p.add_argument("--test", required=True, help="e.g. 2024-01-01:2025-06-30")
    p.add_argument("--timeframe", default=None)
    p.add_argument("--capital", type=float, default=None)
    p.add_argument("--slippage-bps", type=float, default=None)
    _add_instrument_flags(p)
    p.set_defaults(func=cmd_walkforward)

    p = sub.add_parser("validate", help="pre-deployment report: regimes + walk-forward on real data")
    p.add_argument("--config", default=None, help="optional JSON scenario config")
    p.add_argument("--strategy", default=None)
    p.add_argument("--symbols", nargs="+", default=None)
    p.add_argument("--benchmark", default="NIFTY", help="regime-labelling benchmark symbol in store")
    p.add_argument("--events-csv", default=None, help="macro events CSV (defaults to config/events.csv)")
    p.add_argument("--train", required=True)
    p.add_argument("--test", required=True)
    p.add_argument("--universe", default=None, help="point-in-time universe CSV (symbol,valid_from,valid_to)")
    p.add_argument("--timeframe", default=None)
    p.add_argument("--capital", type=float, default=None)
    p.add_argument("--slippage-bps", type=float, default=None)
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
    p.add_argument("--capital", type=float, default=1_000_000)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("instruments", help="refresh the instrument master")
    p.add_argument("--segment", default="NSE_FNO")
    p.set_defaults(func=cmd_instruments)

    p = sub.add_parser("data-report", help="coverage and data quality report for stored bars")
    p.add_argument("--timeframe", default="daily")
    p.add_argument("--symbols", nargs="+", default=None)
    p.set_defaults(func=cmd_data_report)

    p = sub.add_parser("db-init", help="initialize/migrate SQLite WAL database")
    p.set_defaults(func=cmd_db_init)

    p = sub.add_parser("preflight", help="verify Dhan token, static IP, kill-switch, and live readiness")
    p.add_argument("--skip-ip-check", action="store_true", help="skip egress IP vs registered IP comparison")
    p.set_defaults(func=cmd_preflight)

    p = sub.add_parser("promotion-check", help="evaluate Q5 20-session paper-to-live promotion gate")
    p.add_argument("--strategy", required=True)
    p.add_argument("--bt-expectancy", type=float, default=None, help="replayed backtest expectancy (INR/trade)")
    p.set_defaults(func=cmd_promotion_check)

    p = sub.add_parser("backup", help="run online SQLite + config/journal backup and optional restore drill")
    p.add_argument("--target", default=None, help="backup root directory (default ~/Backups/algo-dashboard)")
    p.add_argument("--retention", type=int, default=30)
    p.add_argument("--restore-check", action="store_true", help="verify SHA256 checksums and SQLite integrity")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("eod-report", help="run EOD summary report, backup, log rotation, and optional outbox flush")
    p.add_argument("--flush-alerts", action="store_true", help="deliver pending SMTP alerts in SQLite outbox")
    p.set_defaults(func=cmd_eod_report)

    p = sub.add_parser("generate-launchd", help="generate macOS LaunchAgents + caffeinate plists")
    p.add_argument("--out-dir", default=None, help="target directory (default ~/Library/LaunchAgents)")
    p.set_defaults(func=cmd_generate_launchd)

    return parser


def main(argv: list[str] | None = None) -> None:
    configure_logging()
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.load()
        args.func(args, settings)
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        sys.exit(130)
    except AppError as exc:
        logger.error("[%s] %s", exc.error_code, exc.message)
        print(f"Error [{exc.error_code}]: {exc.message}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        logger.exception("Command %s failed", getattr(args, "command", "algod"))
        print(f"Error ({type(exc).__name__}): {sanitize_text(str(exc))}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
