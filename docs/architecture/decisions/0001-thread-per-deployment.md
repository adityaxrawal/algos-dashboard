# 0001 — One isolated worker thread per deployment

**Context.** Paper and live deployments run a trading loop each. The alternatives were threads in the API process or an
OS process per deployment.

**Decision.** One thread per deployment, each owning its broker, `RiskManager`, journal directory and DB rows keyed by
`deployment_id`. Nothing is shared in memory; an exception only ends that deployment.

**Consequences.** Simple to test and supervise. A hard crash, OOM or API restart stops *all* workers (see 0002), and a
hung native call can stall the interpreter. Moving to processes later does not change the API or tables because the
worker interface (`preflight/start/pause/resume/stop/alive`) is the seam. Revisit before running many live strategies.
