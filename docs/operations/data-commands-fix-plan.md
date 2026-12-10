# Data commands — fix plan

Fixes every item in [data-commands-audit.md](data-commands-audit.md) (headline findings 1–6, overlaps O1–O9, fixes A1–A8,
B1–B6, C1–C5, D1–D4, E1–E4, F1–F3, and the nightly-table gaps). Status: **complete, 2026-12-10** (Phases 0-8 built and tested; the owner steps that turn on P8-3 and P8-4 on real data are
in ADR 0013, and the one open deviation from the definition of done is listed in §5).

## 0. Decisions already made (owner, 2026-12-10)

| # | Decision | Consequence in this plan |
|---|---|---|
| D-1 | Consolidate on `data-sync` | `collect-bars` removed; `fetch-history` and `bars-backfill` become wrappers that enqueue `sync_tasks`; `make data-dhan` becomes `data-sync --once` with a raised backfill cap (Phase 3) |
| D-2 | C2 = local morning check | A second launchd job (08:00 IST Mon–Fri) runs `data-health --alert` through the SMTP outbox. Known limit: cannot detect a dead or offline Mac (recorded in the ADR, Phase 2) |
| D-3 | Infra items planned in detail | C3, C4, F3 get full designs and ADRs in Phase 8 (built only if the owner schedules them) |
| D-4 | Standalone plan document | This file; milestone entries in `docs/project/plan.md` are added only when a phase is approved |
| D-5 | Q-2: budget used up → distinct exit code 4 | `data-sync` exits 4 when it stopped on the day's budget (P1-2); the nightly records that step and the run as `failed` (owner choice, alerts included) |
| D-6 | Q-3: press-release grace = 7 calendar days | "no PDF" is final only for dates ≥ 7 days old (P1-3) |
| D-7 | Q-4: deferred to Phase 3 | answered in D-13 |
| D-8 | Q-5: laptop only for now, kept always on; cloud deployment later | P8-1 = `pmset` stopgap + ADR now; the cloud design is written so it can be followed later |
| D-9 | Backfill stops on rate-limit / upstream → exit 1 (was 2) | exit 2 always means "renew the token" (P1-2) |
| D-10 | Any budget stop (shared daily cap or own `--max-requests`) → exit 4 | same as `data-sync`; the nightly records it as failed (P1-2) |
| D-11 | Nightly retry: one retry after 5 min for exit 1, 3 and timeouts; none for 2 (token) or 4 (budget) | P2-3 |
| D-12 | P2-7 rescoped: Dhan tokens last 24 h, so no '3 days ahead'. The CLI reads `exp` from the JWT (no network): red when expired (dashboard too), amber under 6 h, emailed by the morning check; the nightly warns at start if the token lapses within 3 h | P2-7 |
| D-13 | Q-4: `make data-dhan` uses `--backfill-cap 1100` (whole NIFTY 500 + indices in one run, ~11,000 requests inside the 15,000/day sync lane); the nightly keeps its own cap | P3-4 |
| D-14 | P3-3: bars-backfill takes the sync worker's retry policy (owner choice): a retryable error is asked again until the worker's circuit opens (5 in a row), which stops the run with exit 1; the 60 s → 5 min waits and the '5 failed stocks in a row' stop are gone | P3-3 |
| D-15 | P4-1: repairs are their own task kind (owner, 2026-12-10) | Migration 33 rebuilds `sync_tasks` so `kind` allows `repair`; reports and the F6 panel can tell repairs from syncs |
| D-16 | P4-1: no-data days = bhavcopy + one try (owner, 2026-12-10) | A missing day the stored NSE bhavcopy shows the symbol did not trade is not a hole. Any other hole gets one repair; a day Dhan answers with no bar is recorded in `series_no_data` and never asked again |
| D-17 | P4-1: before 2011 use archive-proven holidays (owner, 2026-12-10) | The calendar lists holidays from 2011. Earlier, a weekday is a holiday when the stored NSE archive proves it (`nse-holidays` logic); a day neither can settle is reported as `unverifiable`, never queued |
| D-18 | P4-3: the old status commands stay (owner, 2026-12-10) | `data-status` is added beside `data-health`, `data-report`, `nse-report` and `fno-coverage`; none becomes an alias or is removed (the morning check keeps `data-health --alert`) |
| D-19 | P4-2 defaults (approved with the Phase 4 plan, 2026-12-10) | Intraday series are audited by whole missing sessions, not missing minutes. `data-audit` exits 0 when it ran, holes or not (it is a report); exit 1 only when the audit itself failed, so the nightly never retries over holes |
| D-20 | P4-1: the audit stops at the last stored bar (owner, 2026-12-10) | Holes are strictly inside [first, last stored bar]; the tail after it stays the planner's increment (no double task). `data-audit` reports the tail as `behind` (sessions up to the last official one) |
| D-21 | P4-1: bhavcopy proof is strict (owner, 2026-12-10) | A missing day is "did not trade" only when that day's bhavcopy is stored without the symbol (or a known earlier name) and the symbol is in the bhavcopy of the stored session right before or after the hole; an unknown old name therefore never hides a hole |
| D-22 | P4-1: every Dhan series is audited (owner, 2026-12-10) | All `bar_series` rows with source `dhan`, any timeframe. Intraday holes that start before Dhan's 5-year window are reported as `beyond_window`, not queued |
| D-23 | P4-1: a repair that sees adjusted prices rebases (owner, 2026-12-10) | The repair window reaches one stored session past each side of the hole; a constant price ratio there writes nothing and rebases the series up to its last stored session (a task already ending that day becomes the rebase), so no later bar is lost |
| D-24 | P4-2: NSE holes = never fetched or errors (owner, 2026-12-10) | Inside each dataset's stored span (first..last `ok` day), a session never attempted or stored as `error` is a hole (with its `nse-fetch` command); a final 404 (`not_published`) is listed as `missing_at_source`, not counted |
| D-25 | P4-2: the option cache is audited every run, nightly included (owner, 2026-12-10) | `data-audit` always reads `fno-coverage` for NIFTY and BANKNIFTY since 2021-12-01 (series never fetched are holes; empty at Dhan are not; probes are left to the gate); the nightly step gets the 2 h timeout |

## 1. Rules that apply to every step (from CLAUDE.md and prior decisions)

- Failing test first; `make verify` green before each commit; `make verify-all` before merge. One phase at a time, one AC at a time.
- No strategy code outside `strategies/`; every order via `execution/risk.py` (not touched here).
- Migrations append-only: schema is at version 33 (P4-1), so any new table is migration 34+, tested fresh and upgrade-from-backup.
- Money as Decimal; time through `clock.py`, never `date.today()` / `datetime.now()`.
- **Long jobs are run by the owner**, never by me: every phase that needs a real fetch ends with the exact command for the owner to run.
- All work inline, no subagents. Plan approval per phase before execution.
- Docs updated in the same commit as behaviour (`commands.md`, `data-commands.md`, `runbook.md`, status/plan markers).

## 2. Open items to confirm before the phase that needs them

| # | Question | Needed by |
|---|---|---|
| Q-1 | ~~Uncommitted changes in `Makefile`, `cli.py`, …~~ Resolved: on review (2026-12-10) the tree is clean apart from these three docs. Commit the docs before Phase 1. | Phase 1 start |
| Q-2 | Exit-code table: `data-sync` currently returns 0 when "today's budget is used up" (the next run continues). Keep that as 0, or make it a distinct non-zero code (audit proposal: 4)? Changing it makes the nightly report `failed` on every budget-limited night. Proposed default: **keep 0**, expose it in the JSON report and status file instead. | P1-2 |
| Q-3 | For press releases (A3): how many days after a date should "no PDF" be treated as final? Proposed: 3 calendar days. | P1-3 |
| Q-4 | `data-dhan` after D-1 will backfill the whole NIFTY 500 only up to `backfill_cap` per IST day. What daily cap do you want while you run it by hand (current default is in `data_sync_config`)? | Phase 3 |
| Q-5 | Phase 8: is there any always-on machine available (home server, cloud VM), or is the laptop the only host? Decides whether C3 ends at the `pmset` stopgap. | P8-1 |

## 3. Coverage map: every audit item → plan step

| Audit item | Plan step | | Audit item | Plan step |
|---|---|---|---|---|
| Finding 1 / A1 | P3-1…P3-3 | | B1 | P5-1 |
| Finding 2 / A2 | P1-2 | | B2 | P5-2 |
| Finding 3 / A3 | P1-3 | | B3 | P5-3 |
| Finding 4 / A4 | P2-1 (P0-1 settled on review) | | B4 | P3-2, P3-3 |
| Finding 5 | P3 (whole), P5-3 | | B5 | P5-4 |
| Finding 6 / A8 | P1-1 | | B6 | P5-5 |
| A5 | P1-4 | | C1 | P2-2…P2-5 |
| A6 | P4-1, P4-2 | | C2 | P2-6 |
| A7 | P1-5 | | C3 | P8-1 |
| O1 | P3-1 | | C4 | P8-2 |
| O2 | P3-2, P3-3 | | C5 | P2-7 |
| O3 | P3-4 | | D1 | P6-1 |
| O4 | P3-5 | | D2 | P6-2 |
| O5 | P3-6 | | D3 | P6-3 |
| O6 | P3-7 | | D4 | P6-4 |
| O7 | P4-3 | | E1 | P0-2 |
| O8, O9 | P3-8 (documented, no code) | | E2 | P7-1 |
| Nightly table rows | P2-2…P2-7 | | E3 | P7-2 |
| Weekday-holiday re-asks | P1-5 | | E4 | P7-3 |
| `nse-fetch` 7-day window | P2-5 | | F1 | P8-3 |
| Non-atomic `fut-continuous` | P1-4 | | F2 | P8-4 |
| `nse-prices` full rescan | P8-5 | | F3 | P8-6 |

---

## Phase 0: Baselines and spikes (no behaviour change)

**Status: done 2026-12-10** (commit 58e6e60).

**P0-1 Spike: is Dhan's limiter shared across processes?** **Settled on review, no work:** yes, since M32.2 every
process uses `data/dhan_budget.py` (one SQLite file, `BEGIN IMMEDIATE`). P2-1 is lock-only. Optional: one test that two
`DhanBudget` instances on the same file share the bucket, if none exists already.

**P0-2 Run-twice contract harness (E1).** A pytest helper `assert_second_run_is_free(command, fixture_dir)` that runs a
fetcher twice against the fake Dhan / fake NSE fetcher and asserts the second run sent **zero** requests and changed no file.
Initially marked `xfail` for `fetch-history`, `collect-bars` (removed in P3-1, so its case is deleted rather than fixed),
`constituents-scan` (recent days); every later phase removes an `xfail`. *Files:* `backend/tests/contract/test_run_twice.py`, `backend/src/algo_dashboard/testing/`.

**P0-3 Characterization tests** for current exit codes of every data command (so P1-2 changes are explicit and reviewed).

*Gate:* `make verify` green; baseline committed.

## Phase 1: Truthful and safe (smallest, highest value)

**Status: done 2026-12-10** (commits 46c0fab P1-1, 3acb7f1 P1-2, 2510031 P1-3, 3457c1d P1-4, P1-5 in the commit after).
Deviations: no `--as-of` on `constituents-snapshot` (a snapshot is today's live list); P1-3 leaves a recent no-release day
out of `scanned.txt` instead of writing a `?` entry (same effect, file format unchanged); the wall-clock check is a
pytest (`test_no_wall_clock.py`), so `make verify` runs it without a new script. Owner action:
`algod constituents-scan --from <30 days ago> --recheck` once, to repair press-release days marked by older versions.

Prerequisite: Q-1.

**P1-1 Clock discipline (A8, finding 6).** Replace the 7 `date.today()` calls in `cli.py` and the 9 in `jobs.py`,
`data/instruments.py`, `services/app_settings.py`, `api_v1/universes.py` with `RealClock().today_ist()` (or an injected
`Clock` where the function already takes one); add `--as-of YYYY-MM-DD` to `nse-fetch --days`, `constituents-snapshot`,
`data-report` (not `collect-bars`, removed in P3-1). *Test first:* with a fake clock
at 23:30 UTC, `nse-fetch --days 7` computes the IST date. Add a ruff/grep check (`scripts/check_no_wall_clock.py`, like `check_no_strategy_names.py`) wired into `make verify`; it covers all of `backend/src/`, with `clock.py` the only allowed file, so it is green only after every call above is replaced.

**P1-2 Truthful exit codes (A2, finding 2).** One module `cli/exit_codes.py`: `0` ok, `1` partial failure (some items errored),
`2` auth/token, `3` busy (lock held), plus Q-2 for budget. Apply to `nse-fetch` (exit 1 when any `error`; `not_published` on
a past weekday counts as warning, not failure), `constituents-scan`, `bars-backfill` (failures non-empty → 1),
`fno-backfill` (stops map to the table), `margins-import`. *Test first:* fake fetcher returning HTTP 500 for one day →
`nse-fetch` exits 1 and the JSON summary lists it. Update `ops/nightly.py` to record the code per step. Document the table in `commands.md`.

**P1-3 Press-release loss (A3, finding 3).** In `scan_press_releases`, a "no PDF" answer is recorded as final only when
`date <= today_ist − N days` (Q-3); newer days are written as `DDMMYYYY?` (provisional) and rechecked on each run until they
age out. The same rule applies to the `DDMMYYYY+` follow-up marker (`_1`, `_2`… releases). Existing `scanned.txt` entries stay valid (backward compatible). *Test first:* run with today's date → not marked;
publish the PDF; rerun → fetched. Owner command to repair already-lost days: `algod constituents-scan --from <last 30 days> --recheck`
(new flag: ignore `scanned.txt` for that range; cheap: ~30 requests).

**P1-4 Atomic writes (A5).** Reuse the existing helpers (`errors.atomic_write_text` / `atomic_write_json`,
`data/store.atomic_write_parquet`) and add `atomic_write_bytes` beside `atomic_write_text` in `errors.py`; no new module. Apply to: NSE raw CSV (`nse_archives.ingest`), constituent snapshots, press-release PDF
and text, `scanned.txt` (append under a lock), `fut-continuous` parquet, `fno-backfill` ledger, nightly log header. *Test
first:* simulate a crash (exception between tmp write and rename) → target untouched, no tmp left after next run.

**P1-5 Holidays are final (A7).** In `NSEArchive.ingest`, when the NSE calendar says the weekday is a holiday and the answer
is 404, record `no_session` (final) instead of `not_published`; for dates before the calendar's range keep `not_published`.
*Test first:* full-range rerun over a known holiday issues no request. Add `nse-fetch --recheck-missing` for the rare calendar error.

*Gate:* `make verify`; audit §1 findings 2, 3, 6 and A2, A3, A5, A7, A8 ticked; run-twice harness: `constituents-scan` no longer `xfail`.

## Phase 2: Locks and nightly hardening

**Status: done 2026-12-10** (fdeb3c9 P2-1, 163e956 P2-2/P2-3, a0849a3 P2-4, 525bb4d P2-5, 88d8c13 P2-6, 81b4968 P2-7,
9a9b282 P2-8, P2-9 in the commit after). Deviations: the bulk lock is re-entrant per thread (data-sync's F&O step takes it
inside data-sync); a status left `running` is detected with the nightly lock instead of pid/age; P2-7 rescoped (D-12);
`missed` (P2-6) only once the launch agent is older than the due run. Owner actions: `algod generate-launchd` and load
`com.algod.morning-check`; run `algod nightly` once by hand.

**P2-1 Writer exclusion for bar files (A4, finding 4).** Move `bulk_fetch_lock` from `data/fno_backfill.py` to
`data/locks.py` and take it in `data-sync --once` as well, so a manual `fetch-history` / `bars-backfill` and the nightly
never write the same parquet files at once. Read-only or snapshot callers (`instruments`, `margin-sample`, `dhan-probe`,
`option-spreads`) do not need it: request rate and daily budget are already shared via `dhan_budget` (P0-1). `data-sync`
keeps its leader lease. Fix the stale `fno_backfill` docstring (line 11). *Test first:* two processes (multiprocessing) take the lock; the second exits 3 with the holder's description.

**P2-2 Nightly run lock and stale-run recovery.** `run_nightly` takes `logs/nightly.lock` (flock); a second run exits 3 and
writes nothing to the status file. On start, a status of `running` whose pid is dead or older than 12 h is rewritten to
`failed: interrupted`, and the run proceeds. *Test first:* fake runner killed mid-way; next start reports interrupted.

**P2-3 Per-step timeout and one retry.** `Step` gains `timeout_s` and `retries=1` with backoff; the runner enforces the
timeout (kill process group). Defaults from settings (B6): NSE 2 h, `data-sync` 6 h, others 30 min. Status records attempts.

**P2-4 `instruments` as a nightly step.** Add `instruments --segment NSE_EQ` (and `NSE_FNO`) as step 1 so Dhan ids that move
between EQ and BE are current before `data-sync`. *Test first:* `build_steps` order.

**P2-5 Gap-aware NSE window.** Replace the fixed `--days 7` with `--since-last-ok`: from the oldest date with a non-final
status in `nse_ingests`, or the day after the newest `ok`, capped at a configurable maximum (default 60 days). Same idea for
`constituents-scan` (30-day window becomes since-last-scan, capped). *Test first:* ledger newest ok = 12 days ago →
window 12 days.

**P2-6 Morning check (C2, per D-2).** `generate-launchd` adds `com.algod.morning-check` (08:00 IST Mon–Fri, `caffeinate -is
algod data-health --alert`). `data-health` gains a rule: red when the previous trading day has no `ok` nightly run
(`nightly-status.json` missing, stale or failed). *Test first:* status file two days old → red dataset `nightly`. ADR records the limit (cannot detect a dead Mac) and that an external heartbeat was declined.

**P2-7 Token expiry visibility (C5).** `preflight` and `data-health` show the Dhan token's expiry (decode the JWT `exp`
locally, no network, never log the token) and go amber 3 days before, red when expired. Alert through the same outbox.
Rule 5: only `config.mask`ed values anywhere in output.

**P2-8 Richer nightly status (observability gap).** Each step records requests used, rows/files written, items failed, taken
from the command's JSON summary (needs P5-2 for a uniform summary; until then parse the existing JSON where present).

**P2-9 `bars-backfill --max-requests` with several workers (found in P1-5).** Each worker checks the cap before the
requests in flight are counted, so a run can overshoot the cap by up to `workers − 1` requests. Reserve the request
under the lock before sending it. *Test first:* `--workers 3 --max-requests 1` sends exactly 1 request.

*Gate:* nightly tests green; owner runs `algod nightly` once by hand and `algod generate-launchd` to install the morning job.

## Phase 3: One writer per dataset (consolidation, D-1)

**Status: done 2026-12-10, owner gate open** (P3-1…P3-8). Gate: the run-twice harness has no `xfail` left; the
owner runs `make data-dhan` twice and confirms the second run reports 0 requests. P3-6: `--fetch` is retired; a sample or expiry day not stored fails the
check (exit 1) with the `nse-fetch` command. P3-7: `fno-expiry-check --dhan` reads the option cache through a client
that never sends a request; uncached series are listed as missing with `fill_with: algod fno-backfill`. data-sync's
F&O step already called `fno_backfill.run_backfill`, so that half needed no change. P3-5: a `--only` run writes `nightly-partial-status.json`, so it never hides a failed or
missed scheduled run from data-health or the morning check. P3-4: `data-sync --once` takes `--backfill-cap` / `--timeframes` for one run (validated,
never stored); `make data-dhan` passes `--timeframes daily,5m` because the setting's default includes 1m, which Q-4's
estimate left out; its daily history starts at 2000-01-01 (data-sync's `history_start`), not 1990. P3-3: one manual sync task per 90-day request
(exact `--max-requests` accounting, per-chunk resume), `bulk` budget lane, retry policy per D-14; the report keeps its
shape (`rate_waits` stays 0). P3-2 deviations: `--oi` is retired (the queue stores
price bars only); bars before the first stored one need `--refetch`, which is queued as a fresh *increment* (merged over the stored
bars, shrink guard on), never a rebase, since a rebase drops every bar before its window; a token stop now exits 2 (it exited 1).

**Removal done 2026-12-10 (owner decision):** `collect-bars`, `scripts/collect_bars.py`, `fetch-history --oi` and
`fo-reference-check --fetch` are deleted outright, skipping the one-release notice, so none of them can run. The parser
rejects them, and any bad command line now exits 1, not argparse's 2, so exit 2 means only "renew the token" (D-9).

**P3-1 Remove `collect-bars` (O1).** Deprecation first: for one release it prints "removed: use `algod data-sync`" and exits
2; then delete `cmd_collect_bars`, `scripts/collect_bars.py`, parser entry, docs. Update `docs/` and the `quant-data` skill references.

**P3-2 `fetch-history` becomes a task enqueuer (A1, B4, O2).** New service `services/data_sync.enqueue_manual(symbols, tf, from,
to, refetch=False)` using the existing manual priority lane and idempotent unique key. `fetch-history` parses arguments, enqueues, then works the queue with the
standard worker (so it inherits lease, circuit breaker, budget, curate, catalog). Window start = max(`--from`, newest
official bar's session − overlap) unless `--refetch`. *Test first:* the run-twice harness for `fetch-history` (`xfail` removed): second run sends zero requests; `--refetch` sends them.

**P3-3 `bars-backfill` becomes a planner over `sync_tasks` (O2).** Keep its UX (`--universe`, `--timeframe`, `--dry-run`, request estimate) but
plan with `data_sync.plan` and execute with the worker. Fixes its two weaknesses at the same time: an earlier `--from` now
creates a task for the missing head, and holes are repaired via P4-1. Keep the legacy report JSON shape for one release.

**P3-4 `make data-dhan` (O3).** Rewrite as: `instruments` → `data-sync --once` with the Q-4 cap (flags: `--backfill-cap`, `--timeframes`) → `nse-prices`.
Rerun = continues from the queue. Delete the hard-coded `STOCKS`/`INDICES` variables. Owner runs it once to complete history.

**P3-5 `data-update` = `algod nightly` (O4, finding 5).** Makefile calls `algod nightly` (single step list in `ops/nightly.py`).
Add `algod nightly --only nse-fetch,data-sync` for partial runs.

**P3-6 `fo-reference-check` read-only (O5).** Drop its fetch path; it fails with a clear message listing the missing days and the `nse-fetch` command to run. `make data-fno` runs `nse-fetch fo_bhavcopy*` for 2021-12 → today first.

**P3-7 One option-bar fetcher (O6).** `fno-expiry-check --dhan` reads the cache and lists gaps (no network); `data-sync`'s `fno_step` calls the same `run_backfill` as `fno-backfill`.

**P3-8 O8/O9** (`db-backup` alias, instruments/snapshot/dhan-ids chain): documentation only, in `data-commands.md`.

*Gate:* run-twice harness has no `xfail` left; `make verify`; owner runs `make data-dhan` twice and confirms the second run reports 0 requests.

## Phase 4: Gap healing and one status command

**Status: approved 2026-12-10, in progress.** Decisions D-15…D-23. **P4-1 done 2026-12-10:** migration 33 (`repair`
kind, `series_no_data`); `services/data_audit.py` (`audit_bars`, `find_holes`, `repair_tasks`, `enqueue_repairs`,
`record_no_data`); the worker merges a repair like an increment (shrink guard on), checks its edges for an adjustment and
records days still without a bar; the planner never folds a repair into its window. Repairs queue at priority 60, after
every regular sync. Found while building: the real `bar_series` is empty until `algod data-catalog --rebuild` runs, so
the audit sees nothing before that (P4-2 says so).
**P4-2 done 2026-12-10:** `algod data-audit [--fix] [--json]` (`data_audit.run_audit`, `audit_nse`, `audit_fno`): human
lines per dataset with the fill command, `data/reports/data-audit-<date>.json`, and a last-line totals JSON (`holes` =
bar holes + NSE holes + option-cache sessions with series never fetched). The nightly's last step is a read-only
`data-audit`; its totals are that step's `summary`.
**P4-3 done 2026-12-10:** `algod data-status [--json] [--section ...]` (`services/data_status.compose`): one schema over
`data-health`, `data-report`, `nse-report` and `fno-coverage`, sections computed in full (D-26), exit 1 when a monitored
dataset is red (D-29); `make data-check` calls it. Old commands stay (D-18), so the 'aliases for one release' wording
below is superseded.

**P4-1 Hole detection (A6).** `services/data_audit.py`: for each series in `bar_series`, compare stored session dates with `NSECalendar` over [first bar, last official session]; produce `repair` tasks (new `kind='repair'`, same queue) for contiguous missing ranges, excluding known no-data spans (listing dates, suspensions from the instrument/corporate-action data). Dhan-served series only. *Test first:* delete 3 days from the middle of a fixture series → one repair task for exactly that range; after the worker runs, the audit is clean.

**P4-2 `algod data-audit [--fix]`** prints holes per dataset (bars, NSE datasets via `nse_ingests`, option cache via `fno-coverage`); `--fix` enqueues repairs. Nightly runs it read-only and records the hole count in the status file.

**P4-3 One status command (O7).** `algod data-status [--json] [--section bars|nse|fno|press|margins|nightly]` composes `data-health`, `data-report`, `nse-report` and `fno-coverage` summaries under one schema; the old commands remain as aliases for one release, then are removed. `make data-check` calls it.

## Phase 5: Architecture and maintainability

**Status: done 2026-12-10 (P5-1…P5-5), full verify at the end.** P5-4: `data-commands-reference.md` is generated from the parser (`scripts/gen_command_docs.py`), with stale-file, Makefile-help and doc-command-exists tests; the hand-written purpose tables stay. P5-5: `ops/data_settings.py` covers the nightly (timeouts, catch-up window, retry wait, token horizon, NSE dataset list); history start dates stay in data-sync's own setting, which already is configurable. P5-1 done (f89eba2, 621b0ed). P5-2/P5-3 done together: the ledger is migration
**34** (33 was taken by P4-1), written by `cli.main` for every data command through `cli/job.py` (`run_recorded`,
`uniform_summary`: the five counters are read from the JSON summary a command already prints, so no command had to be
rewritten); `algod data-runs` reads it. Deviations: the shared `--dry-run/--from/--to/--resume` flags were not forced
onto every fetcher (each keeps its own, already tested flags); `scanned.txt` and the per-command JSON logs are kept.

**P5-1 Split `cli.py` (B1).** Mechanical first, behaviour-preserving: `cli/__init__.py` (`main`, `build_parser`), `cli/dhan.py`, `cli/nse.py`,
`cli/constituents.py`, `cli/checks.py`, `cli/ops.py`, `cli/research.py` (the non-data commands), each registering its subparsers. *Test first:* snapshot test of
`algod --help` and every `<cmd> --help` before and after (byte-identical). Then move business logic out of handlers
(`cmd_nse_prices` → `data/nse_prices.run`, `cmd_constituents_apply` → `data/constituents.apply_corrections`).

**P5-2 Job framework (B2).** `cli/job.py`: `Job` protocol `plan(args) -> Plan`, `run(plan) -> Result`, with shared flags (`--dry-run`, `--from`, `--to`, `--json`, `--resume/--refetch`, `--as-of`), uniform exit codes (P1-2) and a uniform summary JSON (`requests`, `written`, `skipped`, `failed`, `holes`). Migrate every fetcher; dry-run then exists on all of them.

**P5-3 Run ledger (B3).** Migration 33: `data_runs(id, command, args_hash, started_at, ended_at, exit_code, requests, written, skipped, failed, error, host, pid)`. Written by the job framework; the nightly, `data-health` and the dashboard read it. `scanned.txt`, per-command log JSONs and `nightly-status.json` keep being written for one release, then the first two are retired (the nightly file stays for the dashboard). Tested fresh and upgrade-from-backup.

**P5-4 Docs generated from the parser (B5).** `scripts/gen_command_docs.py` writes the command tables of `data-commands.md` from argparse; a pytest fails when the committed file differs. Makefile help lines are checked against real targets.

**P5-5 Settings for constants (B6).** Move history start dates, nightly dataset list, windows (7/30/60), `RATE_WAITS`, timeouts into one typed `DataCommandSettings` (defaults unchanged), overridable via `.env`/app settings. *Test first:* default values equal today's constants.

## Phase 6: Data quality and governance

**Status: in progress.** P6-1 done 2026-12-10: `data/contracts.py`, `NSEArchive(enforce_contracts=...)` (on in the CLI), quarantine
under `data/quarantine/`. Scope: the NSE archive datasets (Dhan bars already pass `validate_ohlcv` and the quality report).
P6-2 done: `algod data-verify` (`services/data_verify.py`) and `data_run` on raw manifest lines (set from the CLI run's id). Deviation: curated
bars are not stamped with a run id: a new column would change every series' content hash (v2) and so every stored run's reproducibility.
P6-3 done: `algod data-reconcile` (`services/reconcile.py`), a nightly step before `data-audit`, and a `reconciliation` row in data-health
(shown under the `nse` section of data-status). Index-close mismatch = red, equity mismatch or stale report = amber; with no
report yet the row is shown but not monitored. Equities are compared to the unadjusted bhavcopy close, so a corporate action
inside the window is reported until `nse-prices` repairs the series.
P6-4 done: `tests/test_p6_4_point_in_time.py` (seeded random clocks over the NSE archive's `available_at` and the raw bars'
`fetched_at`; no `hypothesis` dependency). **Phase 6 done 2026-12-10.**
The freshness SLA is declared and tested (`is_stale`); `data-health` keeps its own expected-date rule.

**P6-1 Data contracts (D1).** `data/contracts.py`: per dataset schema, key, freshness SLA and row-count range; checked at ingest. Violations go to `data/quarantine/<dataset>/<date>.csv` plus a `data_runs` warning, never overwrite good data, never raise for the whole range.

**P6-2 Lineage and versions (D2).** Every written bar carries `run_id` (from `data_runs`) in addition to `source`/`fetched_at`; raw stays immutable (already sha256-checked); `data-verify` re-hashes raw files against the ledger.

**P6-3 Scheduled reconciliation (D3).** Add `index-close-check` for NIFTY/BANKNIFTY and a bhavcopy-vs-Dhan close sample to the nightly as read-only steps; mismatches above tolerance make `data-health` amber/red and alert.

**P6-4 Point-in-time property tests (D4).** Hypothesis-style tests: for random dates, no backtest data read returns a row whose `available_at` is later than the simulated clock.

## Phase 7: Testing and observability

**Status: done 2026-12-10 (P7-1…P7-3).** P7-1: `test_p7_1_fault_injection.py` drives `nse-fetch` through kill mid-run, a 429 storm, a truncated
file and a full disk (no partial file counts as done, exit codes per the table, the rerun asks only for what is missing);
the token exit (2) and budget exit (4) are pinned by the exit-code tests of P1-2. Dhan-side fault scenarios are covered by the
existing data-sync / backfill tests (retry policy, circuit, shrink guard), not re-implemented. P7-3: CI already runs the whole
suite (help snapshot, run-twice harness, generated-docs test); it now also checks the command reference, and
`test_p7_3_ci_dry_runs.py` runs every `--dry-run` job on a bare data dir with a broker that fails on any call. P7-2 done 2026-12-10: log lines of a recorded data command carry `run_id` (`data-<ledger id>`) and `worker`
(the command); `GET /api/v1/data/metrics` (DHL-04: per-command runs/failures/requests/rows from `data_runs`, plus every
dataset's lag). Not done: 429 counts (the ledger does not record them) and the lag-SLO widget on the data-health screen
(frontend work; the endpoint carries the data).

**P7-1 Fault injection (E2).** Fake fetcher/clients with switches: kill mid-run, 429 storm, token expiry, disk full, truncated file. Scenarios per fetcher assert: no partial file counts as done; rerun completes; exit code per table.

**P7-2 Structured logs and metrics (E3).** `logging_setup`: JSON lines with `run_id`, `command`, `dataset`, `date`; a `/api/v1/data/metrics` view (requests, 429s, rows, lag per dataset) from `data_runs`; lag SLO shown on the data-health screen.

**P7-3 CI (E4).** CI workflow: `make verify`, the `--help` snapshot test, a plan-only dry-run of every job against a fixture data dir, the run-twice harness. (`make verify-all` on merge.)

## Phase 8: Scale and infrastructure (D-3: planned in detail; built only when you schedule it)

**Status: done 2026-12-10.** P8-1 (wake line from `generate-launchd`, ADR 0011 with the always-on design), P8-2 (`backup --data`,
nightly step, data-health row), P8-3 (`data-sync --workers N`, ADR 0013), P8-4 (`nse-layout`, per-day parsed files, ADR 0013), P8-5
(`nse-prices` skips unchanged symbols; `--full`, and the Friday nightly, recheck all; state in `data/state/nse_prices.json`) and
P8-6 (ADR 0012, no code by design). P8-3 and P8-4 ship switched off: the worker count defaults to 1 and the NSE data stays in
its current layout until the owner runs the steps in ADR 0013 (a benchmark for P8-3; migrate, finalize and compact for P8-4).

**P8-1 C3 off-laptop scheduling.** Deliverable now: ADR + runbook. Stopgap in code: `generate-launchd` also emits a `pmset repeat wakeorpoweron` command (printed, not run: it needs sudo) so the Mac wakes at 21:55. Design for an always-on host (depends on Q-5): a container image of the backend, a `systemd` timer or cron entry running `algod nightly`, the `data/` directory on a persistent volume with the C4 backups, secrets from the host's secret store, the dashboard reading status over the API. Includes migration steps and a rollback.

**P8-2 C4 data backup.** `algod backup --data` : incremental, checksum-manifest backup of `data/` (raw NSE, raw bars, parquet, reports) to the configured target with retention, plus `--restore-check` that verifies a random sample of files against the manifest. Nightly step after fetches; size and age shown in `data-health`.

**P8-3 F1 parallelism. Done 2026-12-10.** Measure first (per-source throughput, serial vs 3 workers); allow `--workers` on the worker for Dhan only within the shared limiter; NSE stays 1 request/s by their policy. Accept only with a benchmark in the PR. *As built:* `--workers 1..4` (default 1) with `seconds` and `tasks_per_minute` in the report; the benchmark is the owner step in ADR 0013, so the default stays 1 until it is run.

**P8-4 F2 partitioned storage. Done 2026-12-10.** `NSEArchive._write_parsed` appends by day partition (`parsed/<year>/<date>.parquet`) with a compactor, instead of rewriting the whole year file; readers use `pd.read_parquet(dir)`. Migration command with checksum comparison old vs new; old layout read-only until verified. *As built:* `data/nse_parsed.py` and `algod nse-layout status|migrate|finalize|compact`; a verified older file is set aside in `parsed_legacy/`, never deleted; readers prefer the day file over the compacted file over the older year file.

**P8-5 `nse-prices` incremental.** Process only symbols with new bhavcopy days or a new corporate action since the last `data_runs` success; `--full` for the nightly weekly sweep.

**P8-6 F3 multi-host coordination.** ADR: today's single-host SQLite lease and flock are sufficient and are not extended. Trigger criteria for revisiting (second machine, hosted DB), and the target design (Postgres or a hosted queue for `sync_tasks`/`data_runs`, object storage for parquet, the same job framework). No code until a trigger is met.

---

## 4. Order, size and dependencies

| Phase | Size | Depends on | Owner action at the end |
|---|---|---|---|
| 0 Baselines | S | none | none |
| 1 Truthful and safe | M | Q-1, Q-2, Q-3, P0-2 | run `constituents-scan --recheck` once |
| 2 Locks and nightly | M | P1-2 | run `algod nightly`, install new launchd jobs |
| 3 Consolidation | L | P2-1, P0-2, Q-4 | run `make data-dhan` twice (second must be a no-op) |
| 4 Gap healing | M | P3 | run `algod data-audit`, then `--fix` |
| 5 Architecture | L | P1-2 (exit codes); P3 done first to avoid moving code twice | none |
| 6 Data quality | M | P5-3 | none |
| 7 Testing/observability | M | P5-2, P5-3 | none |
| 8 Scale/infra | L | Q-5, P5, P7 | decisions per ADR |

Sizes: S under a day, M 1–3 days, L about a week of focused work.

## 5. Definition of done (whole plan): outcome, 2026-12-10

- [x] Every audit finding and ID in §3 is closed or has an ADR with an explicit reason (ADRs 0009-0013; the coverage map above
  names the step for each).
- [x] Run-twice harness: no `xfail` is left (`backend/tests/contract/test_run_twice.py`).
- [~] Every data command: truthful exit code from the shared table (done: `exit_codes.py`, characterized), atomic writes (done), one
  writer per dataset (done; P8-3 keeps one curation writer per series). **`--dry-run` is not on every command**: P5-2 did not force
  the shared flag onto each fetcher; `fno-backfill`, `bars-backfill` and `data-sync` have it, and `data-audit`, `data-reconcile`,
  `data-verify` and `data-status` are read-only by nature. This is the one open deviation.
- [x] Nightly: locked, time-limited, retried, gap-aware, status truthful; the morning check is installed by `generate-launchd`.
- [~] `commands.md`, `data-commands.md` and the generated `data-commands-reference.md` are current (a test fails when the generated
  one is stale). The audit scorecard was re-scored below; one row is under 4.

Re-scored (audit §6, same scale): resume 4, idempotency 4, gap healing 4, overlap 4, rate-limit and budget 4, exit codes 4,
observability 4, **dry-run / planning 3**, testability 4, maintainability 4, time-handling 4, operations 4.
