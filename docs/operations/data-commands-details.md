# Data commands: how it works

The picture behind [data-commands.md](data-commands.md). The diagrams are Mermaid, which GitHub and most Markdown viewers render.

---

## 1. Where data comes from and where it ends up

Everything under `data/` is written by exactly one kind of job, and raw responses are kept before anything is curated, so a bad
curation can be redone without fetching again.

```mermaid
flowchart LR
  subgraph Sources
    D[Dhan Data API]
    N[NSE public archives]
    I[NSE Indices press releases]
    M[Dhan margin sheet]
  end

  D -->|data-sync, fetch-history,<br/>bars-backfill, fno-backfill| RAW_D[(data/raw/dhan<br/>manifest + checksums)]
  RAW_D -->|curate| BARS[(data/daily, 5m, 1m<br/>one parquet per symbol)]
  D -->|fno-backfill| FNO[(data/fno<br/>option cache)]

  N -->|nse-fetch<br/>1 request/s| RAW_N[(data/raw/nse and nse/*/raw<br/>raw files + nse_ingests ledger)]
  RAW_N -->|parse + contract checks| PARSED[(data/nse/*/parsed<br/>one file per trading day)]
  RAW_N -.->|breaks a contract| Q[(data/quarantine)]
  PARSED -->|nse-prices| BARS

  I -->|constituents-scan| PR[(data/nse/constituents<br/>press releases)]
  PR -->|extract, apply, build| U[(data/universes<br/>point-in-time)]
  M -->|margins-import| REF[(data/reference/margins)]

  BARS --> CAT[(algo.db: bar_series catalog)]
  BARS --> BT[Backtests, paper, live]
  PARSED --> BT
  U --> BT
```

| Zone | Written by | Notes |
|---|---|---|
| `data/raw/` | fetchers | Immutable source responses; `data-verify` re-hashes them |
| `data/daily`, `5m`, `1m` | the sync worker, `nse-prices` | Curated bars, one file per symbol; one writer at a time (`data/state/curate.lock`) |
| `data/nse/<dataset>/` | `nse-fetch` | `raw/<date>.csv` and `parsed/<year>/<date>.parquet` |
| `data/fno/` | `fno-backfill` | 1-minute option cache |
| `data/universes/` | `constituents-*` | Point-in-time index membership; `universe-lock` makes one read-only |
| `data/state/` | all jobs | Budget database, locks, `nse_prices.json` fingerprints |
| `data/logs/`, `data/reports/` | jobs | Nightly status and logs; check reports |
| `data/algo.db` | everything | Catalog, sync queue, `nse_ingests`, `data_runs` ledger |

---

## 2. The nightly job

```mermaid
sequenceDiagram
  autonumber
  participant L as launchd 22:00 IST
  participant N as algod nightly
  participant S as Steps
  participant H as data-health (08:00 IST)
  L->>N: start (caffeinate)
  N->>N: take the nightly lock, write status "running"
  loop each step, one retry on failure
    N->>S: instruments, nse-fetch, data-sync, nse-prices
    N->>S: constituents-scan, margins-import
    N->>S: backup --data, data-reconcile, data-audit
    S-->>N: exit code (0 ok, 1 partial, 2 token, 3 busy, 4 budget)
  end
  N->>N: write data/logs/nightly-status.json
  L->>H: next morning
  H->>H: last scheduled run never started? interrupted?
  H-->>H: red + one email per day
```

A step that fails does not stop the rest: each is independent, and the status file records every step's exit code and duration.

---

## 3. The Dhan sync queue

`data-sync` plans work as tasks in the `sync_tasks` table. A worker leases a task, fetches, writes the raw file, curates the bars and
updates the catalog. A task whose worker died is retaken after its 120-second lease runs out.

```mermaid
stateDiagram-v2
  [*] --> queued: planned (increment, backfill, repair, manual)
  queued --> leased: worker leases (one transaction, so one worker per task)
  leased --> done: raw file written, bars curated
  leased --> queued: retryable failure (network, 429), tried again
  leased --> failed: not retryable
  leased --> waiting_token: Dhan rejected the token
  waiting_token --> queued: token renewed
  queued --> cancelled: no longer needed
  done --> [*]
  failed --> [*]
  cancelled --> [*]
```

```mermaid
flowchart TB
  Q[(sync_tasks queue)] --> W1[worker 1]
  Q --> W2[worker 2<br/>--workers 2..4]
  Q --> W3[worker N]
  W1 & W2 & W3 --> B{Dhan budget<br/>shared SQLite}
  B -->|token bucket per category<br/>background lanes 3 req/s| API[Dhan API]
  API --> W1 & W2 & W3
  W1 & W2 & W3 --> LOCK[one curation lock]
  LOCK --> F[(bar files)]
  B -. daily total 100,000<br/>sync lane 15,000, bulk lane 83,000 .-> STOP[exit 4 budget]
```

Order of work: deployed instruments first, then indices, live intraday, daily, the rest (`PRIORITY` in `services/data_sync.py`).
The first stop result (token, budget, open circuit breaker after 5 retryable failures) stops every worker.

---

## 4. NSE ingest and per-day storage

```mermaid
flowchart LR
  F[nse-fetch<br/>per dataset, per day] --> R{HTTP answer}
  R -->|404 on a calendar holiday| NS[no_session, final]
  R -->|404 otherwise| NP[not_published, retried]
  R -->|200 but wrong date inside| NS2[no_session]
  R -->|200 right date| RAW[write raw/date.csv + sha256]
  RAW --> P[parse]
  P --> C{contract check<br/>columns, unique key,<br/>row-count range}
  C -->|breaks| QU[quarantine + reason.txt<br/>error, retried next run]
  C -->|ok| W[atomic write parsed/year/date.parquet]
  W --> L[(nse_ingests: ok)]
```

Storage layout after `nse-layout migrate`, `finalize` and `compact`:

```mermaid
flowchart TB
  subgraph Before
    A1[parsed/2025.parquet<br/>whole year, rewritten on every new day]
  end
  subgraph During
    B1[parsed/2025.parquet<br/>still read]
    B2[parsed/2025/2025-12-01.parquet<br/>...one file per day]
  end
  subgraph After
    C1[parsed/2025/_compact.parquet<br/>past years merged]
    C2[parsed/2026/2026-12-10.parquet<br/>current year, one file per day]
    C3[parsed_legacy/2025.parquet<br/>set aside, never deleted]
  end
  Before -->|migrate: copy and compare every day| During
  During -->|finalize: verify, then move old file aside<br/>compact: merge day files| After
```

When a date is in more than one place the first source wins: day file, then compacted file, then the older year file. A re-fetched day
therefore always replaces what was stored.

When a strategy asks for data "as of" a time, a row is visible only once `available_at` has passed: end-of-day files at 21:00 IST on the
trade date, the F&O ban list at 08:00 IST on its own date.

---

## 5. How health is decided

```mermaid
flowchart TB
  S[dataset's last stored day] --> L{sessions behind<br/>the expected day}
  L -->|0| G[green]
  L -->|1| A[amber]
  L -->|2 or more| R[red]
  E[ingest errors in the ledger] -->|any| R
  R --> X[data-health and data-status exit 1]
  X --> M[--alert: one email per red dataset per day]
```

Other rows in the report: `nightly` (red when last night's run was missed or interrupted), `reconciliation` (red on an index-close
mismatch, amber on an equity sample outside 1%), `data_backup` (age of the newest snapshot), `margins`, `calendar`, `events`.

---

## 6. The check commands and what each one proves

```mermaid
flowchart LR
  subgraph Fresh
    H[data-health]
  end
  subgraph Complete
    AU[data-audit<br/>holes inside stored spans]
    NR[nse-report, nse-holidays]
  end
  subgraph Correct
    RC[data-reconcile<br/>Dhan vs NSE closes]
    IC[index-close-check]
    FR[fo-reference-check,<br/>fno-expiry-check]
  end
  subgraph Unaltered
    V[data-verify<br/>re-hash raw files]
  end
  ST[data-status] --> H & AU & NR & RC
  ST --> OUT[one report, exit 1 if red]
```

| Question | Command |
|---|---|
| Is it up to date? | `data-health` |
| Is anything missing in the middle? | `data-audit` |
| Do two sources agree? | `data-reconcile`, `index-close-check` |
| Are the F&O rules and lots right? | `fo-reference-check`, `fno-expiry-check` |
| Is a raw file still what was downloaded? | `data-verify` |
| All of it at once | `data-status` |

---

## 7. Exit codes

```mermaid
flowchart LR
  E0[0 ok] --- E1[1 partial:<br/>run again]
  E1 --- E2[2 token:<br/>renew it]
  E2 --- E3[3 busy:<br/>wait]
  E3 --- E4[4 budget:<br/>after IST midnight]
```

| Stop reason inside a fetch | Exit code |
|---|---|
| none | 0 |
| rate limit, upstream error | 1 |
| auth | 2 |
| budget, daily cap | 4 |

---

## 8. The run ledger

Every data command is recorded in `data_runs` (command, argument hash, start and end, exit code and a uniform summary of `requests`,
`written`, `skipped`, `failed`, `holes`). Log lines carry `run_id=data-<id>` and the command, `algod data-runs` lists them, and
`GET /api/v1/data/metrics` serves the same data to the UI (per command: runs, failed runs, requests, written, failed items, last exit code, durations).

```mermaid
flowchart LR
  CLI[algod data command] --> RR[run_recorded]
  RR -->|start| DB[(data_runs)]
  RR --> CMD[command runs, JSON summary captured]
  CMD --> RR
  RR -->|finish: exit code + summary| DB
  DB --> DR[algod data-runs]
  DB --> API[GET /api/v1/data/metrics]
```

---

## 9. Backups

`backup --data` writes `<target>/data/data-<UTC stamp>/` with a `manifest.json` (size, mtime, sha256 per file). A file unchanged since
the previous snapshot is a hard link, so a daily snapshot costs only the new files. `--restore-check` verifies the snapshot against
its manifest. The newest snapshot's age is a row in `data-health`.
