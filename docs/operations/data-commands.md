# Data commands

Run from the repository folder. Every command is **safe to re-run**: days already stored are skipped and failed or
missing days are retried. Each writes a log to `data/logs/<command>-<date>.log` and keeps the Mac awake while it runs.
`make data-help` prints this list.

| Command | What it does | Time |
|---|---|---|
| `make data-update` | Tops up everything for the last 7 days: NSE files, Dhan daily + 5-minute for the indices and NIFTY 500, new press releases. Run any evening after 22:00 IST. | ~10 min |
| `make data-nse` | NSE archives, full history: bhavcopy 1995 → today (with delivery %), delivery file 2002 →, ban list 2008 →, participant OI 2012 →, official index closes 2012 →. | ~10 h |
| `make data-dhan` | Dhan prices for NIFTY, BANKNIFTY, India VIX and the NIFTY 500 stocks: daily (full history, split/bonus-adjusted) and 5-minute (last 5 years). | ~1–2 h |
| `make data-releases` | NSE Indices press releases since 2005, kept as PDF + text: the record of index membership changes. | ~6 h |
| `make data-universe` | Refreshes the Dhan instrument list and today's NIFTY 500 list, then redrafts the NIFTY 500 change log for review. | ~1 min |
| `make data-check` | Quality report for every NSE dataset, holidays found in the archive, Dhan vs NSE official closes for NIFTY and BANKNIFTY. Writes `data/reports/data-check-<date>.txt`. | ~2 min |
| `make data-everything` | `data-nse`, `data-dhan`, `data-releases` one after another, then `data-check`. | ~18 h |

## Typical use

- **First time / after a long gap:** open three terminal tabs and run `make data-nse`, `make data-dhan` and
  `make data-releases` at the same time (they call different servers), then `make data-check` when all three finish.
- **Routine:** `make data-update` in the evening, or install the nightly job once (NSE files only):
  `.venv/bin/algod generate-launchd && launchctl load ~/Library/LaunchAgents/com.algod.nse-nightly.plist`.
- **After an index rebalance (March / September):** `make data-universe`, then review
  `data/nse/constituents/nifty500/changes_draft.csv` and `review.csv`; save the reviewed file as `changes.csv` and
  run `.venv/bin/algod constituents-build nifty500 --from 2005-01-01`.

## Where things land

| Data | Folder |
|---|---|
| Dhan daily / 5-minute bars | `data/daily/`, `data/5m/` (`<SYMBOL>.parquet`) |
| NSE files (raw + parsed) | `data/nse/<dataset>/raw/`, `data/nse/<dataset>/parsed/` |
| Index lists, change log, press releases | `data/nse/constituents/` |
| Logs and reports | `data/logs/`, `data/reports/` |

## Needs

Dhan credentials in `.env` for `data-dhan`, `data-update` and `data-universe` (read-only history calls).
NSE and NSE Indices files are public. Details and traps: the `quant-data` project skill.
