# Checkpoint — end of session (M0–M5 built; M5 browser testing open)

Date: 2026-12-01 · Branch: `dev` (pushed to `origin/dev`)

## State
- **Done:** M0 strip, M1 data layer, M2 broker/system + RT-01, M3 account/watchlists, M4 backtest API, **M5 backtest lab UI + paper trading** (built; see `docs/_work/07-m5-report.md` for per-AC status).
- **Verification at close:** 215 backend tests pass, `make verify` clean (ruff clean), `npm run build` green. **No frontend test runner and no browser testing.**
- **Working tree:** clean except this file (untracked) and `dashboard/tsconfig.tsbuildinfo`.
- **Gitignored (on disk only):** `/docs/`, `/tests/`, `AGENTS.md`, `CLAUDE.md`, `backups/`, `data/`. Specs, reports and all tests live there — back them up separately.
- **Safety artifacts:** tag `pre-strip-snapshot`; DB backup `backups/algo.db.pre-strip-20261130-115414` (gitignored).

## Where things are
- Roadmap/AC: `docs/ROADMAP.md` · reports: `docs/_work/00…07` (M5 = `07-m5-report.md`).
- Backend: `services/{backtest,deployments,...}.py`, `api_v1/{backtests,deployments,risk,realtime,...}.py`, `execution/{paper_worker,db_journal,risk,runner,paper}.py`. DB schema v8 (append-only migrations).
- UI workspaces: F1 Paper deployments · F2 Strategy library (empty) · F3 Instruments · F4 Backtest Lab · F5 Blotter & Risk · F6 Data · F7 Logs · F8 Settings · F9 Broker · F10 System · F11 Account.
- RT-01 client rule (API_SPEC): snapshot sets watermark; apply a delta only if `seq` > watermark (`dashboard/src/api/stream.ts`).

## Decisions taken this session (keep)
- Thread-per-deployment isolation (own state/risk/journal); process isolation deferred (no API change needed).
- Boot recovery: active deployments → `stopped` + "interrupted by restart"; never auto-resume.
- `failed → preflight` retry allowed (spec updated). Kill switch: pause all, stay engaged until released, release does **not** resume; persisted via `kill_switch_events`.
- IS/OOS split by exit date. Global risk limits apply at deployment start; tighter cap wins.
- Paper = F1, Blotter+Risk = F5 (app's slots, not the spec's F7/F9/F10).

## Open items (carry into the next session)
1. **Browser-test the UI** (`npm run dev`, backend on :8000): F1 create/start/pause/stop + live updates, F4 run/clone/compare, F5 kill switch + limits, plus F3/F6/F9/F10/F11 from earlier milestones. Needs a registered strategy (register a test strategy or wait for M6) for forms to enable. Playwright is not installed.
2. **Cost rates unverified** (`backtest/costs.py` marked `UNVERIFIED (2026-11-30)`): verify against Dhan pricing, NSE/SEBI circulars and a real contract note (`POST /api/reports/reconcile`).
3. **Never run against a live Dhan feed** (paper worker tested with a fake feed). Dhan token appears expired and static IP showed MISMATCH (blocks live orders only).
4. **Slippage not shown separately** on paper fills (reference price not stored) — AC "price/slippage/cost breakdown" is partial.
5. `square_off=false` on stop is ignored; deployment `session` settings stored but not applied; no "limit breach" risk events; no unified `ORD-01`.
6. Two RT-01 socket clients in the UI (`hooks/useStream.ts` for System, `api/stream.ts`) — consolidate. Unused API helpers remain in `api/client.ts`.
7. Backtest parameter catalogue is the engine-supported subset (no sizing modes, stops/targets, session windows, walk-forward, F&O); `STR-04..07` presets deferred to M6.
8. CI runs ruff + import sweep + frontend build, not pytest (`/tests` gitignored); no frontend tests.

## Next steps (agreed order)
1. Pause for review of M5 (this checkpoint + `07-m5-report.md`), then browser-test (item 1) and fix what it finds.
2. Verify cost rates (item 2) when online.
3. M6 — live trading with kill switch + first strategy plugin (`docs/ROADMAP.md`). Needs: live pre-flight (token, IP, funds, reconciliation), confirm token flow, Layer 2/3 kill wiring, process isolation decision.

## Resume commands
```bash
cd "/Users/adityarawal/A-B/Projects/Codes/Finance Tools/Algos/algo-dashboard"
git checkout dev && git pull
make verify-all
uvicorn algo_dashboard.api:app --port 8000   # /docs
cd dashboard && npm run dev                  # http://localhost:5173
```

## Notes
- No strategy code exists in `src/`; test-local strategies live only in `tests/`.
- Agent-authored commits use the identity of the local git user; commits carry the Claude co-author trailer.
