# 0013 — Parallel Dhan fetch and per-day NSE storage

Fix plan P8-3 (audit F1) and P8-4 (audit F2). Built 2026-12-10; the two owner-run steps below turn them on for real data.

**Context.** The data sync worked one Dhan request at a time, and every NSE ingest rewrote the whole year's parquet file
(read, drop the day, append, sort, write): the cost of a day grows with the year, and a crash in the write could damage a
year of data (the write is atomic, but the rewrite is large).

## P8-3 — `algod data-sync --once --workers N` (N = 1..4, default 1)

N worker threads lease from the one queue. Leasing is a single IMMEDIATE transaction, so no task is worked twice;
every request goes through the process's `dhan_budget` lanes, so the account's daily allotment and rate are shared by
construction; curation runs under the one data lock, so each series file has one writer while the network waits overlap.
The first stop result (token rejected, budget used up, circuit open) stops every worker, and the exit codes are those of
the single-worker run (2, 4, 1). After the threads finish, one serial pass picks up a task a worker requeued after the
others had gone idle. NSE stays one request a second (their policy); only Dhan tasks go through this path.
The report carries `workers`, `seconds` and `tasks_per_minute`.

**Accepted only with a benchmark** (plan rule). Owner step, on a day with work queued (for example after `make data-dhan`
has planned a backfill), same cap each time so the work is comparable:
`algod data-sync --once --backfill-cap 50 --workers 1`, then `--workers 2`, then `--workers 3`, each from the same starting
queue (`algod data-runs data-sync` keeps the numbers). Keep 2 or 3 only if `tasks_per_minute` rises and the report shows no
`network` results (429s surface as retryable network failures). The default stays 1 until you decide.

## P8-4 — one parsed file per trading day

`parsed/<year>/<YYYY-MM-DD>.parquet` (`data/nse_parsed.py`). A new day is one atomic file write. The older
`parsed/<year>.parquet` files remain readable: per trade date the first source that has it wins, in the order day file,
compacted file (`parsed/<year>/_compact.parquet`), older year file, so a re-fetched day always replaces what was stored and
the layouts can mix during the migration. Every reader goes through `nse_parsed.read` (`NSEArchive.load`, the bhavcopy
loader of `nse-prices`).

`algod nse-layout <status|migrate|finalize|compact> [--dataset ...] [--year ...]`:
- `migrate` copies each older year file into day files and compares every day with what was copied; the older file is not
  touched. Safe to rerun (stored identical days are counted as `already`).
- `finalize` moves an older year file to `data/nse/<dataset>/parsed_legacy/` only after every day verifies again, and
  refuses a year that does not. The file is set aside, never deleted; moving it back restores the old layout.
- `compact` merges a year's day files into `_compact.parquet`, reads it back, then removes the merged day files. Reading
  thousands of small files is slower than one, so compact every past year after migrating.

**Owner steps** (on the real `data/`; take `algod backup --data` first):
`algod nse-layout status`, `algod nse-layout migrate`, `algod nse-layout finalize`, `algod nse-layout compact`, then
`algod data-verify` and `algod nse-fetch bhavcopy --since-last-ok` (a no-op fetch that proves the reader). Rollback before
`finalize`: delete `parsed/<year>/` directories; after it: move `parsed_legacy/*.parquet` back to `parsed/`.

**Consequences.** Ingest cost no longer grows with the year; readers pay a directory listing per year until it is compacted.
The backup (`backup --data`) hard-links unchanged day files, so a daily backup copies only the new day.
