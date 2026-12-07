# Testing

| Suite | Command | Covers | In CI |
|---|---|---|---|
| Python (pytest) | `make verify` (ruff + pytest) | unit, property, golden backtests, API, fault injection against the fake Dhan, migrations, plugin quality bar, API contract | no — `backend/tests/` is untracked ([ADR 0008](../architecture/decisions/0008-tests-and-docs-untracked.md)) |
| Vitest | `cd frontend && npm test` | RT-01 client rules, query-cache patching | yes |
| Playwright | `cd frontend && npm run test:e2e` | real Chromium against an isolated seeded stack: backtest run, paper and live lifecycle, kill switch, presets/promotion, settings, URL filters | yes |
| Repo checks | `python backend/scripts/check_no_strategy_names.py`, `python backend/scripts/check_openapi.py` | platform code is strategy-agnostic; generated API client is current | yes |

## Rules

- Offline only: no network, no real credentials. Broker behaviour comes from `testing/fake_dhan.py`, which can inject
  401, 429/DH-904, 500, slow acks, partial fills, rejects, server-side rate-limit enforcement.
- Failing test first for new behaviour; engine maths gets a property or golden test.
- Browser tests never touch a developer's running servers: dedicated ports, `reuseExistingServer: false`, every
  `DhanClient` forced onto the in-process fake, `.env` never read (`backend/scripts/e2e_server.py`).
- A new plugin needs its golden fixture `backend/tests/fixtures/golden_<id>_expected.json`; `test_plugin_contract.py` then
  checks the rest for every registered plugin automatically.
- After changing an endpoint: `cd frontend && npm run gen:api`, commit `openapi.json` and `src/api/schema.gen.ts`.

## Useful flags

`SIMULATED_FEED=true` for manual demos; `PROMOTION_MIN_SESSIONS` / `…_MINUTES` to exercise the promotion gate quickly
in tests; `python backend/scripts/e2e_server.py 18000` to poke the seeded stack by hand.
