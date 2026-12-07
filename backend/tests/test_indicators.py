from algo_dashboard.backtest.indicators import (
    atr,
    bollinger,
    ema,
    rsi,
    squeeze_on,
    vwap_session,
)


def test_ema_tracks_series(daily_frame):
    out = ema(daily_frame["close"], 10)
    assert abs(out.iloc[-1] - daily_frame["close"].iloc[-1]) < daily_frame["close"].std()


def test_rsi_bounds(daily_frame):
    out = rsi(daily_frame["close"], 14).dropna()
    assert out.between(0, 100).all()


def test_atr_positive(daily_frame):
    out = atr(daily_frame, 14).dropna()
    assert (out > 0).all()


def test_bollinger_ordering(daily_frame):
    bb = bollinger(daily_frame["close"], 20, 2.0).dropna()
    assert (bb["upper"] >= bb["mid"]).all()
    assert (bb["mid"] >= bb["lower"]).all()


def test_vwap_session_returns_full_series(intraday_frame):
    vwap, _ = vwap_session(intraday_frame)
    assert len(vwap) == len(intraday_frame)
    assert not vwap.isna().all()


def test_squeeze_flag_is_boolean(daily_frame):
    flag = squeeze_on(daily_frame).dropna()
    assert set(flag.unique()) <= {True, False}

