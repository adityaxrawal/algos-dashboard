# 0005 — Promotion gate

**Decision.** A strategy may go live only after 20 qualifying paper sessions and an approved review.
A qualifying session is an IST trading day on which a paper deployment of that strategy ran ≥ 120 minutes without
ending in `errored`. Reviews (approve/reject, reviewer, notes ≥ 10 chars) are audited; approval is refused below the
required session count. Both numbers are configurable (`PROMOTION_MIN_SESSIONS`, `PROMOTION_MIN_SESSION_MINUTES`).

**Consequences.** Enforced in the live start path, no bypass. Takes at least 20 trading days per strategy by design.
