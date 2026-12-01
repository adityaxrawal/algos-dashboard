# 0004 — Kill switch semantics

**Decision.** Engage pauses every deployment, blocks new entries, flattens intraday positions and blocks start/resume.
State is the last row of `kill_switch_events`, so it survives restarts. Release only clears the flag — deployments stay
paused and are resumed one by one. Layers: 1 engine, 2 broker cancel-all + close-all, 3 Dhan account kill switch
(disables the account for the day, only when flat). Layers 2/3 need typed `KILL`; releasing with live exposure needs
typed `RELEASE` and a clean fresh reconciliation. Kill/flatten take the same lock as order submission, so a kill waits
for an in-flight order and the next entry is rejected before any broker call.

**Consequences.** Safe by default, slower to recover. Broker auth failure is *not* a kill: the deployment pauses and
waits for a renewed token.
