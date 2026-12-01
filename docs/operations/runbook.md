# Runbook

For whoever operates the platform. Commands run from the repo root with the venv active.

## Configuration (`.env`, never committed; see `.env.example`)

| Variable | Meaning |
|---|---|
| `DHAN_CLIENT_ID`, `DHAN_ACCESS_TOKEN` | broker credentials (also writable from F9; never read back) |
| `LIVE_TRADING_ENABLED` | `true` unlocks creating/starting live deployments (default off) |
| `ALGO_DATA_DIR` | SQLite + parquet root (default `data/`) |
| `ALGO_API_TOKEN` | if set, every non-GET API call and the WebSocket need it |
| `PAPER_CAPITAL` | default paper capital |
| `MAX_CONCURRENT_BACKTESTS` | simultaneous backtests (default 2) |
| `PROMOTION_MIN_SESSIONS` / `PROMOTION_MIN_SESSION_MINUTES` | live promotion gate (20 / 120) |
| `SMTP_HOST/PORT/USER/PASSWORD`, `SMTP_TO` | email alerts (Gmail app password); recipients can also be set on F8 |
| `SIMULATED_FEED` | demo only: random-walk quotes + always-in-session clock — **never** with real money |

## Start / stop

```bash
uvicorn algo_dashboard.api:app --port 8000        # API + OpenAPI at /docs
cd dashboard && npm run dev                        # UI at http://localhost:5173 (proxies /api and the WebSocket)
algod db-init                                      # migrate the database explicitly (the API also migrates on start)
algod generate-launchd                             # macOS LaunchAgents + caffeinate for unattended running
```
On restart every active deployment is marked `stopped` ("interrupted by restart") and nothing resumes by itself.

## Daily routine (trading days)

1. F9: token valid for the whole session, static IP matches, reconciliation `match`.
2. F5: global limits set; kill switch off. F10: no failed jobs; RT LIVE in the top bar.
3. F1: start deployments (paper: START; live: GO LIVE flow). Watch heartbeat age and the log tab.
4. After the close: F5 events, F7 alert history, `algod eod-report` (summary, backup, log rotation).

## Going live (first time, and for every new strategy)

1. The strategy has ≥ 20 paper sessions and an approved review (F2 shows `LIVE ALLOWED`).
2. `LIVE_TRADING_ENABLED=true`, restart the API. Dhan: static IP whitelisted, token ≥ 2 h, account kill switch inactive.
3. F5: set max daily loss and max open positions. Live orders are capped at 1 lot / ₹50,000 until `max_position_value` is
   raised — keep that for the first sessions.
4. F1: create a **live** deployment → GO LIVE → every check must be green → type `<strategy> LIVE` within the 60 s window.
5. Stay on F1/F5 for the first session; know where `KILL ALL` is.

## Kill switch

| Situation | Action |
|---|---|
| Something is wrong, stop trading | F5 or top-bar **KILL ALL** (layer 1): all deployments pause, entries blocked, intraday positions flattened |
| Positions or orders remain at the broker | engage with layer 2 (typed `KILL`): cancels all working orders, closes all positions via the API |
| Must stop the whole account for the day | layer 3 (only when flat): Dhan account kill switch |
| Resuming | F5 RELEASE (typed `RELEASE`; live exposure also needs a clean reconciliation), then resume each deployment on F1 |

## Incident playbook

| Symptom | Meaning | Do |
|---|---|---|
| Deployment `paused`, "broker auth failed" | Dhan rejected the token | F9: renew/replace the token, then RESUME on F1 (the live gate re-runs) |
| Deployment `paused`, "reconciliation mismatch" | broker and local positions differ | F9 → reconcile, read the diff table; flatten at the broker or acknowledge with a written reason; then resume |
| Deployment `errored` ("worker exited unexpectedly") | the worker thread died | read its logs (F1 → LOGS) and F5 events, STOP to clean up, fix, start again |
| Deployment `failed` at start | pre-flight failed | the error lists the checks; fix and RETRY |
| Start refused with `412` | a gate failed | `details.checks` (and the GO LIVE dialog) say which, with the remedy |
| `RT OFF` in the top bar | WebSocket down | the UI reconnects with backoff and resumes; REST data stays correct |
| Alerts not arriving | SMTP not configured / failing | F8 → Alerts (status chip, send test); F7 shows attempts and the last error |
| Unknown working broker orders | orders the platform does not know | cancel them at the broker; they cannot be acknowledged |

## Backup and restore

`algod backup` (SQLite online backup + config/journal, optional restore drill) and `algod eod-report` (adds log
rotation). Back up `data/`, `config/`, `.env` and — because they are untracked — `tests/` and `docs/` too.
Restore: stop the API, replace `data/algo.db*`, start; boot recovery marks active deployments `stopped`.

## Verifying a change before deploying it

`make verify-all` → `cd dashboard && npm test && npm run test:e2e`. The Playwright stack uses a fake Dhan and a throwaway
data directory and never reads `.env`.
