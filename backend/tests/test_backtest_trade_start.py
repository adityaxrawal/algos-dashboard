"""M31.4: a backtest may warm up on earlier bars and trade only from `trade_start` (the promotion baseline re-runs the
gated config over the paper window this way, as the hold-out run does). Absent, the config — and its hash — is unchanged."""

from __future__ import annotations

import pytest

from algo_dashboard.errors import AppError
from algo_dashboard.services.backtest import validate_request

BODY = {"strategy_id": "reference-sma", "timeframe": "daily", "from": "2024-01-01", "to": "2024-06-30",
        "symbols": [{"symbol": "INFY"}], "initial_capital": "100000"}


def test_trade_start_is_kept_only_when_given():
    assert "trade_start" not in validate_request(BODY)  # every earlier run keeps its config hash
    assert validate_request({**BODY, "trade_start": "2024-03-01"})["trade_start"] == "2024-03-01"


@pytest.mark.parametrize("bad", ["2023-12-31", "2024-07-01", "soon"])
def test_trade_start_must_fall_inside_the_window(bad):
    with pytest.raises(AppError) as e:
        validate_request({**BODY, "trade_start": bad})
    assert "trade_start" in e.value.message
