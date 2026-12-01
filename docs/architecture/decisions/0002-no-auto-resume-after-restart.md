# 0002 — Restart never auto-resumes a deployment

**Context.** After a crash or restart the API finds deployments marked running with no worker.

**Decision.** On boot every active deployment becomes `stopped` with `error="interrupted by restart"`; the operator
starts it again deliberately. For live, the start path re-runs the full gate including a fresh broker reconciliation.

**Consequences.** Never trades unattended after an unexpected restart; costs a manual click. Positions held through a
restart are picked up from the per-deployment journal (paper) or discovered by reconciliation (live).
