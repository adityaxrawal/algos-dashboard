# 0012 — Coordination stays single-host (SQLite lease and flock)

Fix plan P8-6 (audit F3).

**Context.** Coordination today is local: the data sync's leader lease lives in `algo.db`, bulk fetchers and the nightly
take `flock`s under `data/`, the Dhan request budget is one SQLite file, and parquet files are written by atomic rename.
All of it assumes one host with one `data/` directory.

**Decision.** Keep it. It is correct for one machine (including several processes on it), cheap, and tested (the lock,
lease and budget tests). It is not extended to multiple hosts: a flock over a network file system is unreliable, and a
second writer on another host would silently double-spend the Dhan budget and race the parquet files.

**Triggers to revisit.** Any of: a second machine must run fetches; `algo.db` must be shared over a network; the nightly
no longer fits its window on one host; data must be served to something that cannot read the local disk.

**Target design if triggered (not built).** Postgres (or a hosted queue) for `sync_tasks`, `data_runs`, `nse_ingests` and
the leader lease (row lock with an expiry, the same semantics as today); object storage for the raw and parquet layers
(immutable raw files map directly onto object keys; curated files become versioned objects with the content hash as
the key); the Dhan budget as one shared counter with the same lanes; the job framework and the `data_runs` ledger
(`cli/job.py`) unchanged. No code until a trigger is met.
