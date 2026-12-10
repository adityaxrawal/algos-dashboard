# 0009 — The nightly data job is watched by a local morning check

**Context.** The nightly data job (`algod nightly`, launchd 22:00 IST Mon–Fri) runs on the owner's Mac. A Mac that is
asleep, off or has launchd unloaded skips the run silently: nothing ran, so nothing alerts. The data-commands audit
(C2) proposed a dead-man's switch. The owner chose a local check over an external heartbeat service (decision D-2,
2026-12-10, in the data-commands fix plan, since removed as complete).

**Decision.** A second launchd job, `com.algod.morning-check`, runs `caffeinate -is algod data-health --alert` at 08:00
IST Mon–Fri. Data health marks the nightly `missed` (red, emailed once a day through the alerts outbox) when the last
scheduled run, a weekday 22:00 IST at least 2 hours ago, never started; `interrupted` when a run died mid-way. A fresh
install (launch agent newer than the due run, no status yet) is not `missed`.

**Consequences.** Covers a skipped night, a failed run and a killed run, as long as the Mac is on at 08:00. It cannot
report a Mac that is off, asleep through 08:00, or without network for email: the owner accepted this limit. Revisit
when the job moves to an always-on host (fix plan P8-1, decision D-8); an external heartbeat then becomes cheap.
