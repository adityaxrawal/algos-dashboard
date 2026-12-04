# Signal research workflow (M18, QS-SIG-01..07)

How a signal goes from idea to the accepted-signal register. The rules behind it are in
[quant system requirements](../project/quant-system-requirements.md) §6.1 and the `quant-research-protocol` skill.

1. **Pre-register.** Write `docs/research/prereg/<id>.md` (template in the `quant-research-protocol` skill): the
   economic reason, the formula, the horizon, the parameter ranges, the data window and the pass/fail thresholds.
2. **Write the signal** as a `Signal` subclass in `src/algo_dashboard/strategies/_shared/signals/<name>.py` with a
   `SignalSpec` (id, version, horizon in trading days, `score` −1..+1 or `rank` 0..1, rationale) and `@register`.
   `compute(panel)` gets wide frames (date × symbol: `open`, `high`, `low`, `close`, `volume`) and returns one
   forecast frame; the value at date *t* may use data up to the close of *t* only. `tests/test_signal_research.py`
   checks every registered signal for scale, determinism and lookahead automatically.
3. **Test it** (research window only; the last 12 months are locked):

   ```
   .venv/bin/algod signal-test <signal-id> --prereg <id> --universe nifty500-pit --from 2016-01-01 \
       --what-changed "first run"
   ```

   Every run appends a row to [ledger.md](ledger.md) (the trial count for the Deflated Sharpe is the number of
   distinct configurations per prereg) and writes a report to `docs/research/reports/`: rank IC and t-stat
   (non-overlapping periods), walk-forward fold signs, IC decay and half-life, quantile spread, turnover, the
   spread net of the Dhan cost model (`backtest/costs.py`, delivery round trip with slippage), coverage, overlap
   with every accepted signal and the §6.1 verdict. Changing the formula, parameters, universe or dates is a new
   version or a new trial; record why with `--what-changed`.
4. **Accept** a signal whose research report passed every §6.1 check (owner's decision):

   ```
   .venv/bin/algod signal-accept docs/research/reports/<report>.md
   ```

   This appends it to [signals.md](signals.md); later signals are checked for overlap (correlation ≥ 0.7 fails)
   against it, so its code and version must stay registered.
5. **Final hold-out** (`signal-test ... --final`) is for the strategy built on accepted signals, once §6.2 has
   passed (requirements §6.3). It runs once per prereg; a second attempt is refused.

**Caveat on data.** The point-in-time NIFTY 500 universe has members without Dhan daily bars (delisted or renamed;
`missing_history` in the command output). Results are optimistic by that much until their prices are loaded from
NSE bhavcopy.
