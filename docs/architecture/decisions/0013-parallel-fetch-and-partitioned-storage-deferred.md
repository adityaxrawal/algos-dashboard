# 0013 — Parallel Dhan fetch and partitioned NSE storage: designed, not built

Fix plan P8-3 (audit F1) and P8-4 (audit F2).

**Context.** Both items change hot paths on real data and both carry an acceptance rule that needs the owner's machine:
P8-3 is accepted only with a benchmark of serial against parallel throughput on the real Dhan account; P8-4 rewrites how
every stored NSE day is laid out and needs a checksum-verified migration of the real `data/nse/`. Neither can be proven
from the fake Dhan and the test fixtures, and a wrong guess on either costs rate-limit budget or stored history.

**P8-3 design.** A `--workers N` option for the data-sync worker, Dhan only, every worker taking its tokens from the same
`dhan_budget` lanes (so the account's limits are never exceeded by construction), one writer per series file (tasks are
per security id, so workers never share a file), the circuit breaker shared. NSE stays one request a second, by their
policy. Benchmark first: run `algod data-sync --once --backfill-cap 50` with 1, 2 and 3 workers on a cold copy and
compare requests per minute and 429 counts; accept 2 or 3 only if throughput rises with no 429s.

**P8-4 design.** `parsed/<year>.parquet` becomes `parsed/<year>/<date>.parquet` (one file per day, written atomically,
no read-modify-write of the whole year), a compactor can merge a year for fast scans, and readers use
`pd.read_parquet(dir)`. A migration command copies, compares row counts and a content hash per day against the old file,
and only then marks the old layout read-only. Until verified the old layout is the source of truth.

**Decision.** Not built in this plan's run. Both stay on the plan; the owner schedules them with a real-data session, and
the first step of each is the measurement above. Until then the current layouts and the single-worker sync stay.
