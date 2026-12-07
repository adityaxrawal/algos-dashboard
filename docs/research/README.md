# Signal research workflow (M18, QS-SIG-01..07)

How a signal goes from idea to the accepted-signal register. The rules behind it are in
[quant system requirements](../project/quant-system-requirements.md) §6.1 and the `quant-research-protocol` skill.

1. **Pre-register.** Write `docs/research/prereg/<id>.md` (template in the `quant-research-protocol` skill): the
   economic reason, the formula, the horizon, the parameter ranges, the data window and the pass/fail thresholds.
2. **Write the signal** as a `Signal` subclass in `backend/src/algo_dashboard/strategies/_shared/signals/<name>.py` with a
   `SignalSpec` (id, version, horizon in trading days, `score` −1..+1 or `rank` 0..1, rationale) and `@register`.
   `compute(panel)` gets wide frames (date × symbol: `open`, `high`, `low`, `close`, `volume`) and returns one
   forecast frame; the value at date *t* may use data up to the close of *t* only. `backend/tests/test_signal_research.py`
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

**Working order (owner, 2026-12-05):** strategy-first. Each strategy names the signal it needs; that signal is
pre-registered and tested (steps 1–4) as one step inside the strategy's plan, then the strategy is tested (step 5).
No stand-alone signal batches. Current plan: the [strategy library](../project/plan.md) (10 strategies, one prereg each, run through the §6.2 gate in batch).

5. **Strategy test (requirements §6.2).** A strategy built on accepted signals gets its own prereg (grid, gates,
   thresholds), then:

   ```
   .venv/bin/algod strategy-test <strategy-id> --prereg <id> --universe nifty500-pit --from 2011-03-01 \
       --to 2025-11-30 --holdout-start 2025-12-01 --grid '{"n_names": [8, 10, 12]}' --prior-trials 5 --workers 10
   ```

   It runs every grid point on the research window, a rolling walk-forward that chooses on training data only,
   the Deflated Sharpe with the ledger's trial count, PBO, 2× costs, the parameter plateau, three sub-periods, the
   drawdown limit (`--dd-limit`, ⅔ of the sleeve stop) and the position-period count. Every grid point is a ledger
   row; the report goes to `docs/research/reports/`. Check 9 is the stress replay (QS-RISK-06, `research/stress.py`):
   named days (2008 crisis … 2024 election result and budgets) inside the window, the data's three largest gap
   opens, and ±5/±10 % gap shocks re-run on the day the selected parameters held the most positions; no scenario
   may breach the sleeve stop (`--sleeve-stop`, default 1.5 × `--dd-limit`). With no named day in the window the
   check, and so the verdict, is `NOT TESTABLE YET`.
6. **Final hold-out** (`signal-test ... --final`) is for the strategy built on accepted signals, once §6.2 has
   passed (requirements §6.3). It runs once per prereg; a second attempt is refused.

**Caveat on data.** Since M17 (f) past NIFTY 500 members' prices are built from NSE bhavcopy: all 1,139 members
of 2011-03 → 2025-11 have daily bars (checked 2026-12-05). 1:4/1:5 bonuses and rights issues in those NSE-built
series stay unadjusted (status item 7(f)).

**Signal returns and costs.** A signal declares how it is traded: `returns` `close_to_close` (held from the close,
delivery) or `next_open_to_close` (opened at the next open, closed by the horizon's close — intraday when the
horizon is 1), and `product` `CNC` or `INTRADAY` for the round-trip cost. An intraday signal pays a full round trip
on both legs every period, whatever its quantile turnover.
