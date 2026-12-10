# 0011 — Where the nightly runs, and how `data/` is backed up

Fix plan P8-1 (audit C3) and P8-2 (audit C4). Decisions D-3, D-8.

**Context.** The nightly (`algod nightly`, launchd 22:00 IST Mon–Fri) and the morning check run on the owner's laptop
(ADR 0009). A sleeping or closed laptop skips the run; the morning check reports it the next day but cannot make it run.
The laptop is the only host for now and is kept always on (D-8). `data/` (raw NSE and Dhan files, parquet, reports,
`algo.db`) is the one thing that cannot be re-fetched cheaply: NSE history is ~10 h of requests, Dhan history is
rate-limited and Dhan re-adjusts old bars, so a lost raw layer is not recoverable at its original values.

**Decision, now (built).**
- `algod generate-launchd` also prints the `pmset` line that wakes or powers the Mac on at 21:55 on weekdays
  (`sudo pmset repeat wakeorpoweron MTWRF 21:55:00`). It is printed, never run: it needs `sudo`.
- `algod backup --data [--target DIR] [--keep N]` writes an incremental, checksum-manifested copy of `data/` (everything
  except `logs/`, `state/live.db*`, `quarantine/` and caches) into a dated folder that hard-links unchanged files to the
  previous backup, so a daily backup costs only what changed. `algod backup --data --restore-check` re-hashes a random
  sample of the newest backup against its manifest. The nightly runs the backup after the fetches, before the read-only checks; `data-health` shows the
  newest backup's age and flags one older than 3 days.

**Design for an always-on host (not built; follow when a host exists).** One small Linux VM (or a home server):
1. a container image of the backend (`pip install ./backend[dashboard,live]`, no frontend), `data/` on a persistent
   volume that also receives the daily backup, secrets from the host's secret store, never in the image;
2. a `systemd` timer (`OnCalendar=Mon..Fri 22:00 Asia/Kolkata`, `Persistent=true` so a missed run starts at boot) running
   `algod nightly`, and a second timer for `algod data-health --alert` at 08:00. `Persistent=true` is what the laptop lacks;
3. the dashboard reads status over the API (`/api/v1/data/health`, `/data/metrics`), so it can stay on the laptop;
4. migration: stop the laptop's launchd jobs (`launchctl unload`), `rsync -a data/` to the volume, run `algod data-verify`
   there, run one `algod nightly` by hand, then enable the timers. Rollback is the reverse: rsync back, reload launchd.
   Never run both hosts at once: the nightly lock is a local flock, not a distributed lock (ADR 0012).

**Consequences.** The laptop stays a single point of failure for the schedule until the owner picks a host; the backup
removes the single point of failure for the data. Backups on the same disk do not survive a disk loss: `--target` should point
at another volume or a synced folder, which the owner chooses.
