"""Walk-forward window generation over bar indexes (half-open [start, end)).

The first training window takes `train_ratio` of the history; the remaining bars are split into `n_windows`
equal test windows that tile it with no gaps or overlap. Each fold trains on the data BEFORE its test window:
  rolling   fixed-length training window ending `purge_bars` before the test starts
  anchored  expanding window from bar 0 up to `purge_bars` before the test starts
`purge_bars` keeps indicator/label lookback in the training tail from reaching into the test window. (An
"embargo" only matters for k-fold schemes that train on data AFTER a test block; forward-only folds never do.)
"""

from __future__ import annotations

from dataclasses import dataclass

MODES = ("rolling", "anchored")


@dataclass(frozen=True)
class Window:
    index: int
    train_start: int
    train_end: int
    test_start: int
    test_end: int


def walk_forward_windows(
    n_bars: int,
    n_windows: int = 5,
    train_ratio: float = 0.7,
    mode: str = "rolling",
    purge_bars: int = 0,
    min_train_bars: int = 20,
    min_test_bars: int = 5,
) -> list[Window]:
    if n_windows < 1:
        raise ValueError("n_windows must be >= 1")
    if not (0.0 < train_ratio < 1.0):
        raise ValueError("train_ratio must be between 0 and 1 (exclusive)")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    if purge_bars < 0:
        raise ValueError("purge_bars must be >= 0")
    train0 = int(n_bars * train_ratio)
    test_len = (n_bars - train0) // n_windows
    if train0 - purge_bars < min_train_bars:
        raise ValueError(f"training window of {train0 - purge_bars} bars is below the minimum of {min_train_bars}")
    if test_len < min_test_bars:
        raise ValueError(f"test windows of {test_len} bars are below the minimum of {min_test_bars}; use fewer windows or more data")
    windows: list[Window] = []
    for i in range(n_windows):
        test_start = train0 + i * test_len
        train_end = test_start - purge_bars
        train_start = 0 if mode == "anchored" else max(0, train_end - train0)
        windows.append(Window(i, train_start, train_end, test_start, test_start + test_len))
    return windows
