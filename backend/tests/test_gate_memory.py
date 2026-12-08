"""The gate must fit in memory: a numpy timeline (no Python set of every bar's timestamp) and a worker count chosen so
every process's copy of the bars fits in half the RAM (the L09 gate on ~644 stocks froze a 24 GB Mac with 7 copies).
A copy is what loading really took, not the bars alone (L09: 1.98 GB of bars, ~4 GB per worker, 3 workers swapped), and
the gate reports every engine run as it finishes (L09 printed nothing for hours inside one stage)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import ClassVar

import pandas as pd
from test_fno_backtest import fno_env  # noqa: F401
from test_gate_runner import toy  # noqa: F401
from test_research_service import env  # noqa: F401

from algo_dashboard.services.gate_runner import Progress, run_calls, workers_for_memory
from algo_dashboard.services.strategy_test import union_timeline

IST = "Asia/Kolkata"


def _frame(stamps):
    idx = pd.DatetimeIndex(stamps).tz_localize(IST)
    return pd.DataFrame({"close": range(len(idx))}, index=idx, dtype=float)


def test_the_timeline_is_every_bar_of_every_frame_once_in_order_in_ist():
    a = _frame(["2025-01-02 09:15", "2025-01-02 09:20", "2025-01-03 09:15"])
    b = _frame(["2025-01-02 09:20", "2025-01-02 09:25"])  # overlaps a, ends before a's last bar
    empty = _frame([])
    got = union_timeline([a, b, empty])
    want = pd.DatetimeIndex(["2025-01-02 09:15", "2025-01-02 09:20", "2025-01-02 09:25", "2025-01-03 09:15"]).tz_localize(IST)
    assert got.equals(want) and str(got.tz) == IST
    # identical to the Python-set construction it replaces
    assert got.equals(pd.DatetimeIndex(sorted(set().union(*[set(df.index) for df in (a, b, empty)]))))


def test_the_timeline_of_no_frames_is_empty():
    assert len(union_timeline([])) == 0


GB = 1024**3


def test_workers_fit_half_the_ram_counting_the_parents_copy():
    # 24 GB Mac: half is 12 GB; a 2.3 GB copy is budgeted at 1.5x = 3.45 GB -> 3 copies = the parent + 2 workers
    assert workers_for_memory(6, int(2.3 * GB), 24 * GB) == 2
    # plenty of RAM: what was asked for
    assert workers_for_memory(6, 100 * 1024**2, 24 * GB) == 6
    # the L09 freeze: ~5 GB a copy leaves room for the parent's copy only -> run in-process, no pool
    assert workers_for_memory(6, 5 * GB, 24 * GB) == 1
    # one copy alone too big for the budget still runs in-process (the only way to run it at all)
    assert workers_for_memory(6, 20 * GB, 24 * GB) == 1
    assert workers_for_memory(1, 1, 24 * GB) == 1


class _InlinePool:
    """Stands in for ProcessPoolExecutor in the same process (the toy plugin is registered here only); records the size."""

    sizes: ClassVar[list[int]] = []

    def __init__(self, max_workers, initializer, initargs):
        _InlinePool.sizes.append(max_workers)
        initializer(*initargs)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, *args):
        f = Future()
        f.set_result(fn(*args))
        return f


def test_the_gate_takes_the_worker_count_that_fits_the_ram(toy, tmp_path, monkeypatch, capsys):  # noqa: F811
    from test_gate_runner import _spec

    from algo_dashboard.services import gate_runner
    from algo_dashboard.services.gate_runner import GateJob, run_strategy_gate

    _InlinePool.sizes = []
    monkeypatch.setattr(gate_runner, "ProcessPoolExecutor", _InlinePool)

    def run(ram, name):
        monkeypatch.setattr(gate_runner, "total_ram_bytes", lambda: ram)
        job = GateJob(prereg="toy-fno", spec=_spec(), research_dir=tmp_path / name, spec_hash="ab" * 32, workers=4)
        return run_strategy_gate(job, toy["settings"])

    pooled = run(64 * GB, "big")  # the toy's bars are tiny: all 4 workers fit
    assert _InlinePool.sizes == [4] and "4 worker(s)" in capsys.readouterr().err
    alone = run(1024, "small")  # 1 KB of "RAM": no pool at all, the parent runs every grid point itself
    assert _InlinePool.sizes == [4]
    err = capsys.readouterr().err
    assert "in this process (no pool)" in err and "of 4 asked" in err
    for k in ("verdict", "selected", "trials", "checks", "grid", "folds"):
        same = json.dumps(pooled[k], sort_keys=True, default=str) == json.dumps(alone[k], sort_keys=True, default=str)
        assert same, k  # how the runs are spread never changes the result (JSON: nan equals nan)


def test_peak_rss_is_in_bytes_and_grows_with_what_the_process_touches():
    # a fresh interpreter: the high-water mark of a long pytest process may already sit above the allocation
    code = ("import numpy as np; from algo_dashboard.services.gate_runner import peak_rss_bytes; "
            "b = peak_rss_bytes(); a = np.ones(300 * 1024**2 // 8); print(b, peak_rss_bytes())")
    before, after = map(int, subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                            check=True).stdout.split())
    assert 10 * 1024**2 < before < 2 * GB  # bytes on every platform (Linux reports KB, macOS bytes)
    assert after - before > 250 * 1024**2


def test_a_copy_is_what_loading_took_when_that_is_more_than_the_bars(toy, tmp_path, monkeypatch, capsys):  # noqa: F811
    from test_gate_runner import _spec

    from algo_dashboard.services import gate_runner
    from algo_dashboard.services.gate_runner import GateJob, run_strategy_gate

    _InlinePool.sizes = []
    monkeypatch.setattr(gate_runner, "ProcessPoolExecutor", _InlinePool)
    monkeypatch.setattr(gate_runner, "total_ram_bytes", lambda: 64 * GB)
    marks = iter([1 * GB, 11 * GB])  # before and after the load: it took 10 GB though the toy's bars are a few KB
    monkeypatch.setattr(gate_runner, "peak_rss_bytes", lambda: next(marks, 11 * GB))
    job = GateJob(prereg="toy-fno", spec=_spec(), research_dir=tmp_path, spec_hash="ab" * 32, workers=4)
    run_strategy_gate(job, toy["settings"])
    err = capsys.readouterr().err
    # 32 GB budget / (10 GB x 1.5) = 2 copies: the parent's alone leaves no room for a worker
    assert _InlinePool.sizes == [] and "10.00 GB per copy" in err and "in this process (no pool)" in err


def test_run_calls_keeps_call_order_and_reports_each_run_as_it_finishes():
    def slow(call):
        time.sleep(call[0])
        return call[1]

    calls = [(0.2, "a"), (0.0, "b"), (0.1, "c")]
    lines = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        got = run_calls(slow, calls, pool, Progress(5, out=lines.append))
    assert got == ["a", "b", "c"]  # results in call order even though "b" finished first
    assert [ln.split()[1] for ln in lines] == ["1/5", "2/5", "3/5"]
    p = Progress(5, out=lines.append)
    assert run_calls(slow, [(0.0, "x")], None, p) == ["x"] and p.n == 1  # no pool: run here, still counted


def test_progress_shows_elapsed_and_a_rough_time_left():
    now = iter([0.0, 600.0, 7800.0])
    lines = []
    p = Progress(4, out=lines.append, clock=lambda: next(now))
    p.done()  # 10 min for 1 of 4 -> ~30 min left
    p.done()  # 2 h 10 min for 2 of 4 -> ~2 h 10 min left
    assert lines[0] == "    run 1/4 done · 10 min elapsed · ~30 min left"
    assert lines[1] == "    run 2/4 done · 2 h 10 min elapsed · ~2 h 10 min left"
    p = Progress(1, out=lines.append, clock=iter([0.0, 30.0, 90.0]).__next__)
    p.done()
    p.done()  # more runs than estimated: no negative time left
    assert lines[-2:] == ["    run 1/1 done · 1 min elapsed", "    run 2 done · 2 min elapsed"]


def test_the_gate_reports_every_engine_run_once_pooled_or_not(toy, tmp_path, monkeypatch, capsys):  # noqa: F811
    from test_gate_runner import _spec

    from algo_dashboard.services import gate_runner
    from algo_dashboard.services.gate_runner import GateJob, run_strategy_gate

    counts = {}
    for ram, name in ((64 * GB, "pooled"), (1024, "alone")):
        _InlinePool.sizes = []
        monkeypatch.setattr(gate_runner, "ProcessPoolExecutor", _InlinePool)
        monkeypatch.setattr(gate_runner, "total_ram_bytes", lambda ram=ram: ram)
        job = GateJob(prereg="toy-fno", spec=_spec(), research_dir=tmp_path / name, spec_hash="ab" * 32, workers=4)
        run_strategy_gate(job, toy["settings"])
        done = [int(m.group(1)) for m in re.finditer(r"run (\d+)(?:/\d+)? done", capsys.readouterr().err)]
        assert done == list(range(1, len(done) + 1)), name  # numbered once each, in order
        counts[name] = len(done)
    assert counts["pooled"] == counts["alone"] > 1
