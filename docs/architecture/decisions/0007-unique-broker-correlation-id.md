# 0007 — Broker `correlationId` is unique per order

**Context.** Dhan de-duplicates on `correlationId`. The adapter used the strategy tag, which repeats between an entry and
its exit, so the exit came back as the entry and the platform believed it was flat while the broker was still long.
Found by driving the reference plugin through the fake Dhan.

**Decision.** `correlationId = "<tag prefix>-<12 hex>"` (≤ 30 chars), generated once per `place()` call and reused only for
retries and reconcile lookups inside that call.

**Consequences.** The tag stays human-readable in the broker UI; timed-out submits remain recoverable.
