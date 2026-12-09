# python-doctor report — backend

- **Tool:** python-doctor 2026.5.11 (`make doctor`, or `python-doctor backend --verbose --no-cache`)
- **Scope:** `backend/` (src + tests). Frontend is not covered.
- **Branch / date:** `feat/m31-funnel`, 2026-12-09. The scan included uncommitted work in the tree.
- **Mode:** read-only. `--fix` was not used and no source file was changed.

## Score

| Scan | Score |
|---|---|
| `backend/` (auto profile) | **46 / 100 — Critical** |
| `backend/` (`--profile web`) | 52 |
| repo root `.` | 57 |

The score is a blunt instrument for this codebase. About half of the lost points come from checks that are false positives or
mismatches with how the repo is laid out (see "Triage"). The real signal is **complexity** and a handful of lint and structure items.

| Category | Score | Findings | Verdict |
|---|---|---|---|
| Security (bandit) | 10 / 25 | 44 | 0 real issues found on spot-check; all sampled hits are false positives |
| Lint (ruff) | 16 / 20 | 4 | Real, trivial, 3 of 4 in an uncommitted file |
| Complexity (radon) | **0 / 15** | 119 | Real. Dominant problem |
| Structure | 0 / 10 | 10 | 6 large files are real; 4 are partly artefacts of scanning `backend/` |
| Imports | 5 / 5 | 0 | Clean |
| Exceptions | 10 / 10 | 0 | Clean |
| Zen (style) | 5 / 15 | 92 | Mostly the same functions as complexity |

## Security: 44 findings, all low-risk on inspection

| Rule | Count | What it is | Assessment |
|---|---|---|---|
| B608 SQL injection | 29 | f-string SQL | **False positive.** Spot-checked `deployments.py` (lines 198, 725), `alerts.py:89`, `portfolio_guard.py:30`, `email_outbox.py:141`, `drawdown_breaker.py:44`, `coverage.py:424`. The interpolated parts are `",".join("?" ...)` placeholder lists, fixed `WHERE` fragments, or a column expression from the internal `_CHECK_SQL` table. Values go through `?` parameters. |
| B311 `random` | 6 | `random.uniform` for retry jitter (`dhan_client.py`, `db/connection.py`) and the seeded fake feed (`feed.py`) | False positive. Not used for security. |
| B105 / B106 hardcoded password | 7 | `access_token=""`, `{"access_token": "invalid"}`, dict keys such as `"token_validity_ok": False` | False positive. No secret literal found. Rule 5 (never log secrets) is unaffected. |
| B403 / B301 pickle | 2 | `execution/isolated.py:112` | Low risk. It is an in-process `pickle.loads(pickle.dumps(exc))` round-trip test, not deserialisation of external data. Worth re-checking that nothing unpickles data that crosses the subprocess boundary. |

The 44 findings cost 15 of the 25 security points, so they produce the "Critical" label. Suppress them with per-line
`# nosec B608` plus a reason, or a bandit config, only if you want a clean score. The remaining B608 sites that were not
opened (`deployments.py` lines 222–1327) follow the same pattern, but I did not read each one.

## Lint: 4 findings (ruff)

| Rule | Location | Note |
|---|---|---|
| ISC004 | `services/holdout_run.py:202`, `:205` | Implicit string concatenation in a collection; needs parentheses or a comma. Uncommitted file. |
| I001 | `services/holdout_run.py:214` | Unsorted import block. Uncommitted file. |
| PERF102 | `cli.py:513` | Iterating `.items()` but using only values. |

`make verify` runs ruff with the pinned 0.17 default rule set. python-doctor enables a wider set (ISC, PERF, I), so these may not
fail `verify`. All four are quick to fix, but `holdout_run.py` is your in-progress M31 work, so I left it alone.

## Complexity: 119 functions over the threshold

The 15 worst, by cyclomatic complexity:

| CC | Function | Location |
|---|---|---|
| 77 | `search` | `data/instruments.py:288` |
| 72 | `approve` | `execution/risk.py:75` |
| 71 | `run` | `backtest/engine.py:290` |
| 69 | `validate_request` | `services/backtest.py:209` |
| 53 | `run_gate` | `research/strategy_gate.py:247` |
| 47 | `create` | `services/deployments.py:254` |
| 46 | `_apply_fill` | `backtest/engine.py:1276` |
| 45 | `extract_press_release_changes` | `data/constituents.py:358` |
| 45 | `normalise_fno` | `services/backtest.py:74` |
| 41 | `_card` | `services/research_pipeline.py:78` |
| 40 | `cmd_library` | `cli.py:492` |
| 37 | `compute_metrics` | `backtest/metrics.py:172` |
| 37 | `find_details` | `data/instruments.py:184` |
| 37 | `put_settings` | `services/app_settings.py:90` |
| 37 | `build_structures` | `services/structures.py:32` |

Hotspot files: `backtest/engine.py` (12 functions), `execution/runner.py` (12), `data/fno_coverage.py` (4),
`services/backtest.py` (4), `strategies/stk_orb/strategy.py` (3), `data/constituents.py` (3).

Two of these matter more than the rest, because they sit on the money path:

- **`execution/risk.py::approve` (CC 72, 115 lines).** Every order goes through it (CLAUDE.md rule 4). A branch-heavy single
  function is hard to test exhaustively. Splitting it into one check per risk rule, each unit-testable, would be the most valuable refactor.
- **`backtest/engine.py::run` (CC 71) and `_apply_fill` (CC 46).** These carry fill and PnL logic. Bugs here corrupt every backtest result.

Refactoring needs behaviour-preserving tests first (rule 2). I did not attempt it.

## Structure

- **Real:** six files over 1,000 lines: `cli.py` (1,590), `execution/runner.py` (1,559), `backtest/engine.py` (1,508),
  `services/deployments.py` (1,334), `api.py` (1,059), `services/backtest.py` (1,045).
- **Real:** no type checker is configured (no mypy or pyright in `pyproject.toml` or the Makefile).
- **Artefact:** "no LICENSE" and "no .gitignore" fire because the scan root is `backend/`. Both exist at the repo root. Scanning
  `.` (score 57) avoids these, but then includes frontend and data directories.
- **Mostly artefact:** "no py.typed". This is an application, not a published library. Adding the marker is harmless but low value.

## Zen (style): 92 findings

31 long functions (over 75 lines), 31 dense lines (multiple statements on one line), 14 functions with too many parameters
(worst: `record_backtest_run` has 15, `run_backfill` has 13, `_run_engine` has 12), 10 deeply nested functions (worst: `_run_backfill`, depth 7), and 6
large classes: `DeploymentService` (49 methods), `TradingLoop` (47), `DhanClient` (34), `PaperWorker` (26), `RiskManager` (21),
plus one more. `execution/alert_email.py` alone has 9 dense-line hits (lines 55–72).

## Suggested order of work

1. Fix the 4 lint items (5 minutes). Do `holdout_run.py` when M31 is committed.
2. Decide on bandit noise: add `# nosec B608 - placeholders only` to the 29 sites, or accept the score. This lifts the headline from
   46 to roughly 60 without touching behaviour.
3. Add characterisation tests, then split `RiskManager.approve` into per-rule checks.
4. Do the same for `backtest/engine.py::run` and `_apply_fill`.
5. Add a type checker (mypy or pyright) at a lenient setting.
6. Split the six 1,000+ line files along existing seams. Do this opportunistically, one milestone at a time.

## What was changed to run this

- `python-doctor>=2026.5` added to the `dev` extra in `backend/pyproject.toml`.
- `make doctor` target added to the `Makefile` (advisory only, not part of `verify`).
- Installed into the project `.venv`. No source files were modified and nothing was committed.

## Reproducing

```
make doctor                                    # verbose scan of backend/
.venv/bin/python-doctor backend --json --no-cache > doctor.json
```

The tool exits 1 when the score is under 50 (the default `--min-score`). Do not wire it into CI as a gate at the current score.

## Follow-up (same day)

| Item | Result |
|---|---|
| `# nosec B608` | Added to all 32 SQL f-string sites (bandit now sees 32, not 29, as the tree changed). Each was read first: placeholder lists, constant table names, fixed kwarg column names. Bandit reports 0 B608. Full suite passed (1473 tests). |
| Lint | The 4 findings were already fixed by later commits. python-doctor lint is now 20/20. |
| `RiskManager.approve` tests | New `backend/tests/test_risk_gates.py`, 28 tests pinning every entry gate and gate order (halts, loss limits, order caps, positions, ban list, surveillance, settlement guard, Phase-1 caps, portfolio check). No source change, so `approve` is still CC 72; these tests are the safety net for splitting it. `approve_group` is already covered by `test_m21_structure_max_loss.py`. |
| Type checker | mypy added to dev extras with a lenient `[tool.mypy]` and `make typecheck` (advisory). Baseline: **261 errors in 60 files**, mostly pandas-stubs `union-attr`/`attr-defined`. Worst file: `data/fo_reference_check.py`. |

Score after: **58/100** (security 17/25, lint 20/20, structure 1/10; complexity and zen unchanged at 0/15 and 5/15).
Complexity is the remaining lever and needs the `approve` / `engine.run` refactors.
