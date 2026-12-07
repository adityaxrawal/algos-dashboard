# CLAUDE.md — Algo Dashboard

## Project Overview
NSE (India) algo trading platform: backtest → paper trade → deploy live, with
every trading parameter selectable from the UI. Broker: Dhan (Trading + Data
APIs). Backend: Python/FastAPI (`backend/src/algo_dashboard`, CLI `algod`).
Frontend: React 18 + TS + Vite (`frontend/`).

**Status:** M0–M6 built and tested (live path against the fake Dhan only); M7 is per-strategy
work gated in code. See `docs/project/status.md` for what is verified and what is open.

## Read the docs first
1. `docs/project/status.md` — what is built / verified / open; then `docs/project/roadmap.md`.
2. `docs/architecture/overview.md` + `docs/development/conventions.md` — layout and rules.
3. The spec you are implementing: `docs/guides/dashboard.md`,
   `docs/api/reference.md`, `docs/architecture/data-model.md`,
   `docs/guides/strategy-plugins.md`.
4. `docs/README.md` indexes everything else (runbook, ADRs, testing, Dhan reference).

## Rules
1. **One milestone at a time** — take the next unfinished AC in
   `docs/project/roadmap.md`; do not spray changes across milestones.
2. **Tests before features** — failing test first for new behaviour;
   `make verify` (ruff + pytest) green before every commit,
   `make verify-all` (adds `npm run build`) before merge.
3. **No strategy code outside `backend/src/algo_dashboard/strategies/`** — no
   strategy-named branches in platform code, no strategy ids hardcoded in
   `api/`, `execution/`, `jobs/`, `cli/` or the UI. Strategies are plugins per
   `docs/guides/strategy-plugins.md`.
4. **Never bypass the engine's risk checks** — every order (backtest, paper,
   live) goes through `execution/risk.py`; no direct broker calls from
   strategies or API handlers.
5. **Never log secrets** — tokens/passwords only via `config.mask`; credentials
   are write-only in the UI/API; `.env` stays gitignored.
6. **Migrations are append-only** — never edit applied migrations, never
   rewrite history; new schema changes = new numbered migration, tested fresh
   and upgrade-from-backup.
7. Money = Decimal / decimal strings (never float); timestamps = UTC in,
   IST displayed; use `clock.py`, not `datetime.now()`.

## Commands
- Backend: `make verify` (ruff + pytest), `algod --help`,
  `uvicorn algo_dashboard.api:app --port 8000` (OpenAPI at `/docs`).
- Frontend (in `frontend/`): `npm run dev`, `npm run build` (tsc + vite), `npm run preview`.

## Skills harness
The skill library at `~/.claude/skills/` still applies — load the relevant
`SKILL.md` before a task (finance skills for trading/backtest/risk work,
`code-review` before commits, `git-workflow-and-versioning` for git).
