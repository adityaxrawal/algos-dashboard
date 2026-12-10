# Data commands audit — overlap, resume behaviour, nightly job, gaps to institutional grade

Audit date 2026-12-10. Companion to [data-commands.md](data-commands.md).
Method: read the code (`cli.py`, `data/*`, `services/data_sync.py`, `ops/nightly.py`, `Makefile`), ran the existing
resume tests (117 passed), ran offline dry-runs against a throwaway data dir (never `data/`), and one probe with a fake
Dhan client to prove rerun behaviour. No real Dhan or NSE call was made, no long job started.
Target bar chosen by the owner: **institutional grade**.

Legend: ✅ meets it · ⚠️ partly · ❌ does not · ➖ not applicable by nature (point-in-time sample).

---

## 1. Headline findings

1. **`fetch-history` is not resumable.** A rerun re-requests the whole `--from … --to` range. Proven with a fake client:
   run 1 and run 2 both sent `daily 2020-01-01..2024-06-28` and `intraday 2020-01-01..2024-06-28`. Merging is idempotent
   (no duplicate rows), but the download is repeated. `make data-dhan` is built on it, so a rerun of data-dhan redoes
   roughly 500 stocks × (1 daily + ~20 five-minute chunk) requests ≈ 10,000 requests, from 1990/2000 again.
   `docs/operations/commands.md` says every data command skips stored days; that is **false for `fetch-history`**.
2. **`nse-fetch` exits 0 even when days failed**, so `make data-nse` and the nightly `nse-fetch` step report success while
   NSE files errored (`cli.py` `cmd_nse_fetch` prints a JSON summary and never exits non-zero). Only `data-health`
   catches it later by freshness.
3. **`constituents-scan` can lose a press release permanently.** A day whose URL returned "not a PDF" is marked scanned
   (`data/constituents.py`, `mark(key)` after `fetch(...) is not None`). If NSE publishes a release after the 22:00 nightly
   run, that date is already in `scanned.txt` and the nightly's 30-day window skips it forever. The same applies to the
   `DDMMYYYY+` marker for same-day follow-up releases (`_1`, `_2`…): once one probe answers "not a PDF", later
   releases for that day are never checked again.
4. **The Dhan step of the nightly job (`data-sync --once`) does not take the bulk-fetch lock.** Only `fetch-history`,
   `fno-backfill` and `bars-backfill` do (`grep bulk_fetch_lock`). This does **not** risk a rate overrun: since M32.2
   every process draws from one SQLite budget (`data/dhan_budget.py`, `data/state/dhan_budget.db`: 4.5 req/s data bucket,
   3 req/s background bucket, per-IST-day lane caps, shared 429 cooldown; CLI = `bulk` lane, `data-sync` = `sync` lane).
   The real risk is **two writers on the same `data/5m/<SYM>.parquet`** (nightly `data-sync` plus a manual
   `make data-dhan` / `bars-backfill`): the store's file lock serialises single appends, but the catalog
   (`bar_series`) is only updated by `data-sync`, so it can go stale. The `fno_backfill` module docstring (line 11,
   "the in-process limiter forgets on exit") is stale since M32.2.
5. **Five different resume mechanisms** exist (see §3). The strongest (`data-sync`, `fno-backfill`, `nse-fetch`) are good;
   the weakest (`fetch-history`, `collect-bars`) are the ones the Makefile's `data-dhan` still uses.
6. **Rule 7 breach:** `cli.py` calls `date.today()` in 7 places (lines 181, 182, 213, 226, 234, 264, 265) instead of
   `clock.py`. On a Mac not set to IST, "today" is wrong for NSE data. Outside `cli.py` the same breach exists in
   data-path code too: `jobs.py` (5: 118, 127, 130, 135, 143), `data/instruments.py` (227, 310),
   `services/app_settings.py:83`, `api_v1/universes.py:49`.

---

## 2. Do any commands overlap?

| # | Overlap | Detail | Recommendation |
|---|---|---|---|
| O1 | `fetch-history` ↔ `collect-bars` | Same client call, same `BarStore.append`. `collect-bars` = last N days, no daily, no lock, no `--from/--to`, no 5-year clamp. Its docstring and the script header say Dhan serves 5 days; the client now serves 5 years. | Remove `collect-bars` (and `scripts/collect_bars.py`); `data-sync` covers rolling collection. |
| O2 | `fetch-history` (5m) ↔ `bars-backfill` ↔ `data-sync` | Three paths write the same `data/5m/<SYM>.parquet`. Only `data-sync` also updates the catalog / `bar_series` through its worker (`_catalog`). | One writer: make `fetch-history` and `bars-backfill` enqueue `sync_tasks`, or retire them once `data-sync` backfills everything. |
| O3 | `make data-dhan` ↔ `make data-update` / nightly | Both fetch Dhan daily + 5m for the same symbols. `data-update` uses incremental `data-sync`; `data-dhan` re-downloads from 1990. | `data-dhan` → thin alias for `data-sync --once` (with a raised `backfill_cap`). |
| O4 | `make data-update` ↔ `algod nightly` | Same steps except `margins-import`, which only the nightly runs. Two hand-copied lists (Makefile and `ops/nightly.py`). | `data-update` should call `algod nightly`. |
| O5 | `fo-reference-check --fetch --expiry-days` ↔ `nse-fetch fo_bhavcopy*` | Both ingest NSE F&O bhavcopy files into the same `nse_ingests` log. `data-nse` already covers every day; `data-fno` re-asks for a subset. Harmless (skip-if-ok) but duplicated intent. | Make `fo-reference-check` read-only; document `nse-fetch` as the only fetcher. |
| O6 | `fno-backfill` ↔ `fno-expiry-check --dhan` ↔ `data-sync`'s `fno_step` | Three paths fetch expired-option bars into `data/fno`. | Keep `fno-backfill` as the one bulk fetcher; `fno_step` calls it. `--dhan` should read cache only. |
| O7 | `data-report` ↔ `data-health` ↔ `nse-report` ↔ `data-check` ↔ `fno-coverage` | Five reporting surfaces, five output shapes (stdout JSON, exit-code text, report files). | One `algod data-status` with sections and a common JSON schema. |
| O8 | `make db-backup` ↔ `algod backup` | Trivial alias. | Fine. |
| O9 | `constituents-snapshot` ↔ `instruments` ↔ `dhan-ids` ↔ `data-universe` | Not duplicates: a chain. `make data-universe` re-runs `instruments` that `data-dhan` also runs. | Fine; note in docs. |

---

## 3. Resume / start-point audit, command by command

Question asked: *first run starts at the given date (inception or the source's limit); rerun resumes where it stopped.*

| Command | First run starts at | Rerun behaviour | Resume key | Verdict |
|---|---|---|---|---|
| `fetch-history` daily | `--from` (default **2022-01-01**, not inception; Makefile passes 1990-01-01, Dhan answers from the listing) | Re-requests the full range every time; merge is idempotent; re-fetches everything if Dhan re-adjusted overlap | none | ❌ |
| `fetch-history` intraday | `--from`, clamped to Dhan's 5 years, chunked in ≤90-day blocks | Re-requests every chunk; merge idempotent on timestamp | none | ❌ |
| `collect-bars` | today − `--days` (default 7) | Re-requests the same window | none (rolling by design) | ⚠️ (and redundant, O1) |
| `bars-backfill` | `max(--from, today − 5y)` | Per stock: newest stored bar's day → end; covered stocks skipped; resumes mid-run after stop/crash; budget + 429 waits | newest bar per stock | ⚠️ ✅ for the tail; ❌ for an earlier `--from` or a hole inside history (a stock with any file up to date is skipped) |
| `fno-backfill` | `--from` (default 2021-12-01) | Per series: file exists → skip; empty answers in a ledger (skip unless `--retry-missing`); API errors retried; atomic writes; daily request budget on disk | one file per (session, offset, type) | ✅ best in the repo. Caveat: a recent "empty" is remembered until `--retry-missing` |
| `data-sync --once` | Catalog empty → `history_start` (daily 2000-01-01, intraday today−5y); new series capped by `backfill_cap` per IST day | Plans (last official bar, last official session]; durable queue, idempotent enqueue, lease, circuit breaker, budget; exit 0/1/2 | `bar_series.last_official_ts` | ✅ Caveats: tail gaps only; depends on catalog freshness; skips `source != dhan` |
| `nse-fetch` | `--from` required (no "inception" default; Makefile hard-codes per dataset); `--days N` for the nightly | Per (dataset, date) in `nse_ingests`: `ok` / `no_session` skipped; `404` and `error` retried | `nse_ingests` row | ✅ resume. ❌ exit code; ⚠️ weekday holidays (404) are re-asked on every full-range rerun |
| `constituents-scan` | `--from` required; scans newest → oldest | `scanned.txt` skips scanned days; network errors retried | `scanned.txt` | ⚠️ resume works; ❌ marks "not yet published" as final (finding 3); exit 0 with errors |
| `constituents-snapshot` | today | Overwrites today's file | date | ➖ point-in-time (cannot backfill) |
| `instruments` | full list | Replaces cache atomically | none needed | ✅ |
| `fut-continuous`, `nse-prices`, `constituents-extract/apply/check/build`, `data-catalog`, `data-freeze-legacy` | derived data, full recompute | Idempotent rebuild; not incremental | none | ✅ correct, ⚠️ cost grows with history (`nse-prices` scans every symbol nightly); `fut-continuous` writes parquet non-atomically |
| `margins-import`, `margin-sample`, `option-spreads`, `dhan-probe` | now | Dated snapshot / sample | none | ➖ a missed night is a permanent gap (unavoidable; needs alerting, §5-A) |
| Report commands (`nse-report`, `nse-holidays`, `index-close-check`, `fo-reference-check`, `fno-expiry-check`, `fno-coverage`, `data-report`, `data-health`) | read-only | n/a | n/a | ✅ |

---

## 4. Nightly job (`algod nightly`, launchd 22:00 Mon–Fri)

Steps: `nse-fetch <datasets> --days 7` → `data-sync --once` → `nse-prices` → `constituents-scan` (30 days) → `margins-import`.

| Parameter | Result | Evidence / note |
|---|---|---|
| Resumes, does not restart | ✅ for each step individually | Each step resumes by its own key (§3) |
| Independent steps | ✅ | A failing step never stops later ones; run state `failed` if any failed |
| Heals long outages | ⚠️ | `nse-fetch --days 7`: Mac off for 8+ days leaves NSE gaps the nightly never refills (only a manual `nse-fetch --from`). `data-sync` heals any length. `constituents-scan` 30 days |
| Step success is truthful | ❌ | `nse-fetch` and `constituents-scan` return 0 on errors (findings 2, 3) |
| Concurrency guard | ❌ | No lock on the nightly run itself: two runs share one status file and log; no bulk lock on `data-sync`, so a manual bulk fetch can write the same parquet files (finding 4; request rate is already shared via `dhan_budget`) |
| Timeouts | ❌ | `subprocess.run` without a timeout; a hung request blocks the night and keeps status `running` |
| Stale "running" state | ❌ | A killed run leaves `state: running` (I found no recovery on next start) |
| Retry of failed step | ❌ | One attempt per night; the next night's window covers it, nothing within the night |
| Instrument master refreshed | ❌ | No `instruments` step. `make data-dhan` refreshes it because Dhan ids change on EQ↔BE moves; the nightly relies on a stale master |
| Alerting | ⚠️ | Health alerts (email per red dataset per day) run after; no alert if the nightly itself never ran (launchd off, Mac asleep). `data-health` shows `nightly: never` but nothing pushes it |
| Observability | ⚠️ | Per-step rc and seconds only; no rows fetched / requests used / gaps per step in the status file |
| Testable | ✅ | `Runner` protocol, injected clock; `test_nightly*.py` pass |

---

## 5. What to implement for institutional grade

Ordered by risk. IDs are referenced in §6.

### A. Correctness and data integrity (do first)
- **A1** `fetch-history`: add resume (start from the newest stored bar's day minus an overlap, unless `--refetch`), or route it through `sync_tasks`. Fix the `commands.md` claim until then.
- **A2** Truthful exit codes everywhere: non-zero when any day/item errored (`nse-fetch`, `constituents-scan`, `bars-backfill` with failures). Document one table: 0 ok, 1 partial failure, 2 auth/token, 3 busy/locked, 4 budget used.
- **A3** `constituents-scan`: only mark a day scanned once it is old enough that the release must exist (e.g. > 2 days), or record "empty at time T" and re-check recent days for a grace period.
- **A4** `data-sync` and the bulk writers (`fetch-history`, `bars-backfill`, `collect-bars`) must not run at the same time: `data-sync --once` takes `bulk_fetch_lock` (or the bulk commands refuse while the `data-sync` lease is held). Rate and daily budget are already shared across processes (M32.2), so no limiter work is needed. Fix the stale `fno_backfill` docstring.
- **A5** Atomic writes everywhere (raw NSE CSV, snapshots, press-release PDF+text, `fut-continuous`, `scanned.txt`).
- **A6** Gap detection inside history, not only at the tail: a `data-audit` that compares stored bars to the NSE calendar and queues the holes (`data-sync` backfill kind `repair`). Same for an earlier `--from` on `bars-backfill`.
- **A7** Holidays: record weekday 404s from the calendar as final so full-history reruns do not re-ask them.
- **A8** Replace every `date.today()` in `cli.py`, `jobs.py`, `data/instruments.py`, `services/app_settings.py` and `api_v1/universes.py` with `clock.py` (rule 7); one `--as-of` option for deterministic replays.

### B. Architecture and maintainability
- **B1** Split `cli.py` (1,713 lines) into a `cli/` package, one module per command group (`dhan`, `nse`, `constituents`, `checks`, `ops`). Handlers only parse arguments and call a service; `cmd_nse_prices` and `cmd_constituents_apply` hold business logic that belongs in `data/`.
- **B2** One **job framework**: every fetch command declares `plan()` (pure, testable) → `run()` → `report()`, with the same `--dry-run`, `--from/--to`, `--json`, `--resume/--refetch`, exit codes and run-summary file. Today dry-run exists on 3 of ~14 fetchers.
- **B3** One **run ledger** table (`data_runs`: command, args hash, start/end, rows, requests, exit, error) replacing `scanned.txt`, budget JSON, per-command log JSONs and `nightly-status.json` side-by-side. `nse_ingests` and `sync_tasks` stay as the item-level ledgers.
- **B4** One writer per dataset (O2, O6): fetchers produce tasks; a single worker writes, curates and catalogs.
- **B5** Generate `data-commands.md` from the argparse tree (a test fails if the doc and parser drift), and derive `data-update` from the nightly step list (O4).
- **B6** Typed settings for hard-coded constants (history start dates, `NIGHTLY_NSE_DATASETS`, windows 7/30 days, RATE_WAITS).

### C. Reliability and operations
- **C1** Nightly: run lock, per-step timeout, stale-`running` recovery, one retry with backoff, `instruments` refresh step, gap-aware window (`--since-last-ok` instead of a fixed 7 days).
- **C2** Dead-man's switch: alert when the nightly has not completed by 23:30 IST or when yesterday's expected session is missing (external heartbeat such as healthchecks-style ping, since a sleeping Mac cannot email).
- **C3** Move scheduling off a laptop for production data (small always-on host/VM, or `launchd` plus `pmset` wake schedule as a stopgap). Institutional data pipelines do not depend on a lid being open.
- **C4** Backups of `data/` itself (parquet + raw), not only the SQLite DB; checksum manifest (the raw store already keeps sha256).
- **C5** Credentials: token expiry date visible in `data-health` and alert 3 days ahead (the nightly already exits 2 on rejection, but only after failing).

### D. Data quality and governance
- **D1** Data contracts per dataset (schema, key, freshness SLA, expected row count range) enforced at ingest, quarantine to `data/quarantine/` instead of raising.
- **D2** Lineage and versioning: every curated bar carries source, fetch run id, generation (the `legacy` freeze is a start); keep raw immutable.
- **D3** Reconciliation as a standing job (Dhan vs NSE close is manual `index-close-check`; schedule and alert).
- **D4** Point-in-time guarantees tested: `available_at` exists on NSE data; add property tests that no backtest read sees data before it.

### E. Testing and observability
- **E1** Contract tests that run each fetcher twice against the fake and assert the second run makes zero requests (the test that would have caught finding 1).
- **E2** Fault-injection tests: kill mid-run, 429 storm, token expiry, disk full, partial file.
- **E3** Structured (JSON) logs with run id, command, dataset, date; metrics (requests, 429s, rows, lag) exposed to the dashboard; SLO on data lag.
- **E4** CI job running `make verify` plus a golden dry-run of every command's `--help` / plan against a fixture data dir.

### F. Scalability
- **F1** Parallelism where the source allows it (NSE is 1 request/s serial: fine; `fetch-history` is serial per symbol while `bars-backfill` uses 3 workers).
- **F2** Partitioned storage (parquet partitioned by symbol/year) so appends do not rewrite whole files (`nse_archives._write_parsed` rewrites the full year file for every day ingested).
- **F3** A real queue/DB for cross-process coordination if a second machine is ever added (today the SQLite lease works for one host only).

---

## 6. Scorecard by parameter (1 = poor, 5 = institutional)

| Parameter | Score | Why |
|---|---|---|
| Resume / no restart on rerun | 3 | Strong in `data-sync`, `fno-backfill`, `nse-fetch`; absent in `fetch-history` (A1) |
| Idempotency of writes | 4 | Merges and upserts are idempotent; some non-atomic writes (A5) |
| Gap healing | 2 | Tail only (A6, nightly window) |
| Overlap / single source of truth | 2 | Three writers for 5m bars (O2) |
| Rate-limit and budget control | 4 | Cross-process SQLite budget with lanes, daily caps and shared 429 cooldown (M32.2); writer exclusion incomplete (A4) |
| Failure signalling (exit codes) | 2 | A2 |
| Observability | 3 | Per-run JSON, health screen; no metrics or run ledger (B3, E3) |
| Dry-run / planning | 3 | 3 of ~14 fetchers (B2) |
| Testability | 4 | 117 resume-related tests pass; no run-twice contract (E1) |
| Maintainability | 3 | Monolithic `cli.py`, duplicated command lists (B1, B5) |
| Time-handling discipline | 3 | `date.today()` x7 in `cli.py`, x9 elsewhere (A8) |
| Operations (nightly) | 3 | Independent steps and status file; no lock, timeout, dead-man (C1, C2) |

---

After the fix plan (2026-12-10) the scores were: resume 4, idempotency 4, gap healing 4, overlap 4, rate-limit and budget 4, exit codes 4,
observability 4, dry-run / planning 3 (three fetchers have it), testability 4, maintainability 4, time-handling 4, operations 4.
See `data-commands-fix-plan.md` §5.

---

## 7. Suggested order

1. A2, A3, A1 (truthful exit codes, press-release loss, fetch-history resume): small, high value.
2. A4, C1 (locks and nightly hardening).
3. O3/O4 (make `data-dhan` and `data-update` aliases of the incremental paths) and remove `collect-bars`.
4. B1–B3 (split CLI, job framework, run ledger).
5. D, E, F as the dataset count grows.

## 8. Not verified

- (Resolved on review: Dhan's rate limit and daily budget are shared between processes via `data/dhan_budget.py`.)
- Real-network behaviour of any command (none was run).
- `data-sync` end to end (only its dry-run plan on an empty dir, and existing tests).
