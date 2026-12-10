# Architecture decision records

Short records of decisions that are costly to reverse. Format: context → decision → consequences. New decisions get
the next number; superseded ones stay and are marked.

| # | Decision | Status |
|---|---|---|
| [0001](0001-thread-per-deployment.md) | One isolated worker thread per deployment | accepted |
| [0002](0002-no-auto-resume-after-restart.md) | Restart never auto-resumes a deployment | accepted |
| [0003](0003-live-start-gate.md) | Live start needs a green pre-flight, a typed confirmation and a one-time token | accepted |
| [0004](0004-kill-switch-semantics.md) | Kill switch pauses everything, persists, and release does not resume | accepted |
| [0005](0005-promotion-gate.md) | Promotion gate: 20 paper sessions + approved review before live | accepted |
| [0006](0006-realtime-state-deltas.md) | RT-01 frames are state-based; clients use a watermark | accepted |
| [0007](0007-unique-broker-correlation-id.md) | Broker `correlationId` is unique per order | accepted |
| [0008](0008-tests-and-docs-untracked.md) | `tests/` is untracked, so CI cannot run pytest | superseded by 0010 |
| [0009](0009-local-morning-check.md) | The nightly data job is watched by a local 08:00 morning check (cannot detect a Mac that is off) | accepted |
| [0010](0010-tests-and-docs-tracked.md) | `tests/` and `docs/` are tracked, and CI runs pytest | accepted |
| [0011](0011-nightly-host-and-data-backup.md) | Nightly stays on the laptop with a wake line; `data/` gets an incremental checksummed backup; always-on host designed | accepted |
| [0012](0012-single-host-coordination.md) | Coordination stays single-host (SQLite lease, flock); triggers and target design recorded | accepted |
| [0013](0013-parallel-fetch-and-partitioned-storage.md) | Parallel Dhan fetch (`data-sync --workers`) and one parsed NSE file per trading day (`nse-layout`); two owner-run steps turn them on | accepted |
