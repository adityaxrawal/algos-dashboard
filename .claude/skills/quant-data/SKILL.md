---
name: quant-data
description: This repo's research data layer — Dhan bar history, NSE public archives (bhavcopy with delivery %, F&O ban list, participant OI, official index closes), index constituents and point-in-time universes, derived holidays, the versioned signal store. Use when fetching, storing, checking or reading any of these, when a signal or strategy needs non-price data, or when a result might be wrong because of the data (survivorship, lookahead, holidays, missing days).
---

# Quant data (algo-dashboard)

Requirements: `docs/project/quant-system-requirements.md` §4.1 (QS-DATA-*). For generic checks also load the global
`data-scrub` and `ohlcv-processing` skills; this file adds only this project's sources, locations and traps.

## Where everything is

| Data | Code | Stored at (`data/` = `ALGO_DATA_DIR`) | Command |
|---|---|---|---|
| Dhan daily / minute bars (equities, indices, India VIX) | `data/store.py` `BarStore` | `data/<timeframe>/<SYMBOL>.parquet` | `algod fetch-history` |
| NSE bhavcopy + delivery, F&O ban list, participant OI, index closes | `data/nse_archives.py` `NSEArchive` | raw `data/nse/<dataset>/raw/<date>.csv`, parsed `data/nse/<dataset>/parsed/<year>.parquet`, log table `nse_ingests` | `algod nse-fetch`, `nse-report` |
| Index constituents → point-in-time universe | `data/constituents.py` `ConstituentStore` | `data/nse/constituents/<slug>/snapshots/<date>.csv`, `.../changes.csv` (= `changes_draft.csv` + reviewed `corrections.csv`); output `data/universes/<slug>-pit.csv` (NSE renames followed) | `algod constituents-snapshot`, `constituents-extract`, `constituents-apply`, `constituents-check`, `constituents-build` (`make data-universe`) |
| Holidays before 2024 | `NSEArchive.derived_holidays` | from the `nse_ingests` log | `algod nse-holidays` |
| Dhan close vs NSE official close | `data/index_close_check.py` | — | `algod index-close-check` |
| Computed signals | `data/signal_store.py` `SignalStore` | `data/signals/<id>/v<n>.parquet`, registry table `signal_versions` | Python API |

India VIX: `algod fetch-history --symbols INDIAVIX --security-id 21 --segment IDX_I --instrument INDEX --from 2010-01-04`.

## Rules

1. **Point-in-time or nothing.** Every NSE row carries `available_at` (UTC). End-of-day files count from 21:00 IST on
   the trade date; the ban list for date D counts from 08:00 IST on D. Read with `load(..., as_of=...)` /
   `read(..., as_of=...)` in anything a strategy or a backtest consumes. A signal for D computed from D's
   bhavcopy can trade on D+1 at the earliest.
2. **Signals are versioned and immutable.** Changing the code or parameters means a new version number; the store
   refuses otherwise, and refuses a recompute that changes stored values. Pass a real `code_hash` (e.g. the git blob
   hash of the signal module).
3. **Survivorship is measured, not assumed away.** Dhan has no history for delisted names. After
   `constituents-build`, `missing_daily_history` lists the members with no bars — report that count with any
   cross-sectional result (QS-DATA-02).
4. **Raw files are kept** with their SHA-256 in `nse_ingests`; re-parse from raw rather than re-download.
5. **Be polite to NSE**: `NSEArchive` waits 1 s between requests. Do not lower it for bulk back-fills.
6. Generic code only: nothing in `data/` names a strategy or a signal (CLAUDE.md rule 3).

## Traps found the hard way (verified 2026-12-03)

- **NSE serves the previous session's bhavcopy with HTTP 200 on holidays and weekends.** Parsers check the date
  inside the file; a mismatch is `no_session`. Never treat "file downloaded" as "market was open".
- The ban list, participant OI and index close files answer **404 (an HTML page)** on closed days. 404 is
  `not_published`, which can also mean "not out yet" — it is never used to call a day a holiday.
- Bhavcopy has padded headers/values (`"SYMBOL, SERIES, ..."`) and `-` for missing delivery (non-EQ series such as
  BE). `-` becomes NaN, never 0.
- **Filter bhavcopy to `series == "EQ"`** for signals. Other series (BE, SM, GS, ...) are different segments, and
  `T0` (T+0 settlement, from 2024-03-28) rows carry the regular EQ close as their `close`.
- On some holidays (all of 2025, 2022-08-09) the bhavcopy and index-close URLs answer 404 instead of a stale file;
  `derived_holidays` counts a day as closed when both are 404 and the date is ≥ 7 days old.
- Participant OI's first line is a title wrapped in doubled quotes; the date comes from that line.
- An empty ban list is the header line ending `: NIL` with no rows.
- **NSE sometimes serves an Excel (.xlsx) workbook at a `.csv` URL** (bhavcopy 2022-08-08). It is logged as `error`
  ("Excel/zip file") and listed by `nse-report`; one bad file never stops a range.
- Constituent lists exist only for **today**. Without a change log, history starts at the first snapshot. Each
  inferred change (a difference between snapshots that no logged change explains) has an uncertain date: look it up
  in the NSE Indices press release and add it to `changes.csv`.
- **Drafted change logs are not facts.** `constituents-extract` reads release tables only: it cannot see a review
  NSE later voided (March 2020, voided 2020-05-13), a revoked inclusion (IREDA, 2024-03-19), or a change described
  only in prose. Always run `constituents-check` (replay from the newest snapshot, following
  `data/nse/reference/symbolchange.csv` renames) and treat every conflict as a missing or wrong row.
- Release tables wrap long company names over several lines ("15" / name / "Ltd. JCHAC"); the extractor joins them.
- Muhurat sessions are short special sessions on holidays; derived holidays do not see them — they live in
  `calendar.DEFAULT_SPECIAL_SESSIONS`.

## Checks before trusting a dataset

- `algod nse-report <dataset> --from ... --to ...`: `not_attempted` and `errors` must be empty, `duplicates` 0,
  `violations` explained. Re-run `nse-fetch` for `not_published` days after 22:00 IST.
- `algod index-close-check --from ...` before any F&O settlement result is trusted (QS-DATA-07).
- `algod data-report` for bar gaps and stale bars (M1 checks).
