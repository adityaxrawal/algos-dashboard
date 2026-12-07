# CONVENTIONS

Status: **in force** for all new and changed code.

## Python (backend)

- Python ≥ 3.10, type hints everywhere; Pydantic v2 at API boundaries.
- Lint: `ruff check src tests` — must be clean.
- Modules: `snake_case`; classes `CapCamel`; constants `UPPER_SNAKE`;
  private helpers prefixed `_`.
- Errors: raise `AppError(message, error_code=…, http_status=…)` — never bare
  `Exception` at layer boundaries; the API turns it into the standard
  envelope. User-facing messages go through `sanitize_text`.
- Logging: `logging` with `log_context(...)` carrying `request_id` /
  `job_id` / `deployment_id` / `worker_id`; structured transition lines for
  every state-machine change. **Never log secrets** (tokens, passwords,
  full credentials) — use `config.mask`.
- Money: `Decimal` in domain/cost code; decimal strings at edges; never
  `float` for money. Prices quantised to the instrument tick.
- Time: use `clock.py` (`Clock` port, UTC in / IST helpers). No
  `datetime.now()` in domain or engine code.
- SQL: bound parameters only; migrations append-only (never edit applied
  migrations; no squash without explicit approval).
- Strategy code: only under `strategies/` and only via
  `docs/guides/strategy-plugins.md`. No strategy-named branches in platform
  code (`if strategy == "…"` is banned).

## TypeScript (frontend)

- Strict TS (`tsc -b` must pass); no `any` at API boundaries — types come
  from `api/v1.ts` (hand-typed, checked against the generated `schema.gen.ts`) — regenerate with `npm run gen:api`.
- Server state via TanStack Query; the Zustand store holds UI state only; filters go in the URL (`useUrlState`).
- Components: function components + hooks; prop types inline
  (`interface`/`type`); no default exports except route components.
- Naming: `PascalCase` components/files, `camelCase` functions/vars,
  `UPPER_SNAKE` module constants.
- Styling: existing CSS-variable classes (`panel`, `mono`, `btn`, …) — reuse,
  don't introduce a second styling system.
- Build: `npm run build` (`tsc -b && vite build`) must stay green.

## Testing

- Offline-only: no network, no real credentials; use synthetic data and `testing/fake_dhan.py` +
  `backend/tests/fixtures/dhan_samples/`. Browser tests (`frontend/e2e`) run an isolated seeded stack that forces every
  `DhanClient` onto the fake and never reads `.env`.
- One assertion theme per test; name states the behaviour
  (`test_<unit>_<condition>_<expected>`).
- Strategy-dependent tests belong with the strategy plugin, not platform
  tests; platform tests may use tiny in-test doubles when a strategy
  instance is unavoidable.
- New engine behaviour ships with: unit test + (where maths is involved)
  property test + golden fixture before the feature counts as done.
- Run `make verify` (ruff + pytest) before every commit;
  `make verify-all` before merging.

## Git

- Conventional commits: `feat|fix|refactor|docs|test|chore(scope): …`.
- One logical change per commit; keep the tree green at every commit.
- No history rewrites, no force-push to shared branches.

## Docs

- Specs live in `docs/*.md` and describe what is built; anything not built is listed in `docs/project/status.md`.
  Contract tests keep the API reference and the generated OpenAPI honest.
- Update the spec in the same change as the code it describes.
