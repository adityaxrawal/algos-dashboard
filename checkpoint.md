# Checkpoint — all roadmap items built; real-broker verification and elapsed paper sessions remain

Date: 2026-12-01 · Branch: `dev`

Read `docs/STATUS.md` first (what is built, verified, open). This file only says how to resume.

## State
- M0–M6 built; M7 gate tooling built (promotion = 20 paper sessions + approved review, enforced at live start).
- Verification at close: 267 backend tests, `ruff` clean, 3 Vitest, 8 Playwright flows (real Chromium, isolated stack,
  fake Dhan only), `npm run build`, OpenAPI + strategy-agnostic checks green.
- Gitignored (back up separately): `/docs/` (incl. `_archive/`), `/tests/`, `AGENTS.md`, `CLAUDE.md`, `backups/`, `data/`.

## Open (cannot be closed from code — see STATUS)
1. First contact with a real Dhan account/feed (start at minimum size, kill switch within reach).
2. Cost rates for F&O exchange charges and 2026 F&O STT; reconcile against a real contract note.
3. 20 real paper sessions per strategy before any live use.
4. CI cannot run pytest unless `tests/` is tracked (decision for the owner).

## Resume
```bash
cd "/Users/adityarawal/A-B/Projects/Codes/Finance Tools/Algos/algo-dashboard"
git checkout dev && git pull
make verify-all && (cd dashboard && npm test && npm run test:e2e)
uvicorn algo_dashboard.api:app --port 8000      # /docs
cd dashboard && npm run dev                      # http://localhost:5173
```
Demo without a broker: `SIMULATED_FEED=true` (random-walk quotes, always-in-session clock; opt-in).
Isolated seeded stack: `python scripts/e2e_server.py 18000` (fake Dhan, never reads `.env`).
