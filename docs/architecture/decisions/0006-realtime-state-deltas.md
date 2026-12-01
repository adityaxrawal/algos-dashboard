# 0006 — RT-01 frames are state-based

**Decision.** Deployment, positions, P&L and orders frames carry the new *state* (e.g. the full positions list), are
published after the DB commit, and positions/P&L only when they changed. A snapshot sets the client's watermark; a delta
applies only if `seq` > watermark. After a reconnect the server sends fresh snapshots and a `resume` replays missed deltas.

**Consequences.** Replays and duplicates cannot corrupt a view, and a client that missed the replay window just takes the
snapshot. The 2,000-frame ring is shared by all channels. Tested by `test_deployments_realtime.py` and Vitest.
