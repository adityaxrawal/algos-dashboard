# ROADMAP

Evidence for "done" is a test name or a command, not a claim. See [status](status.md) for open items.

| # | Milestone | Acceptance (short) | State / evidence |
|---|---|---|---|
| M0 | Platform reset | strategies removed, platform generic | done — `pre-strip-snapshot` tag |
| M1 | Data layer | schema migrations fresh + upgrade; ingest/coverage/gaps/quality | done — `test_m1_data_layer.py` |
| M2 | Broker & system | BRK-01..04, SYS-*, RT-01 snapshot/delta/resume/heartbeat | done — `test_m2_broker_system.py` |
| M3 | Account, instruments, watchlists | cache-first account blocks, reconciliation banner, watchlist CRUD | done — `test_m3_account_watchlists.py` |
| M4 | Backtest API | 202 + hashes + byte-identical re-run; property + golden tests; costs | done; cost verification partial (below) |
| M5 | Lab UI + paper trading | schema forms, clone/compare/CSV; start/pause/resume/stop + heartbeat; fills show price/slippage/costs; kill switch logged; WS resume without loss/duplicates | done — `test_deployments*.py`, `test_deployments_realtime.py`, Playwright flows |
| M6 | Live trading | start refused unless each gate holds; kill switch mid-order halts the order path; restart reconciliation; zero client-side 429s at the limit + DH-904 backoff; first plugin passes the quality bar | built + tested on the fake Dhan — `test_live_m6.py`, `test_dhan_rate_limit.py`, `test_plugin_*.py` |
| M7 | Strategies, one at a time | per plugin: quality bar → golden → 20 paper sessions → promotion review → live at minimum size | gate enforced in code; elapsed sessions are external |

## Cross-cutting (all done unless noted)

CI (lint, import sweep, strategy-agnostic check, OpenAPI drift, Vitest, build, Playwright; audits advisory) ·
OpenAPI-generated TS types (`npm run gen:api`) · Idempotency-Key on every mutation of orders/deployments/risk ·
audit log for every live action. **Not done:** pytest in CI (tests untracked by decision), process-per-deployment.

## Per-plugin checklist (M7)

1. `tests/test_plugin_contract.py` passes automatically for the new id (params schema, determinism, no lookahead,
   intents valid, committed golden fixture).
2. Written hypothesis (template in `01-getting-started.md`).
3. ≥ 20 paper sessions → F2 shows the count → review recorded (approve/reject, reviewer, notes).
4. Live at minimum size via the F1 typed flow; raise `max_position_value` only deliberately (audited).
