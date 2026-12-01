# Contributing

1. Branch from `dev`; one logical change per commit, conventional messages (`feat|fix|refactor|docs|test|chore(scope): …`).
2. Write the failing test first; keep `make verify` green before every commit and `make verify-all` plus
   `cd dashboard && npm test && npm run test:e2e` before merging.
3. Follow [docs/development/conventions.md](docs/development/conventions.md). The hard rules:
   - strategy code only under `src/algo_dashboard/strategies/` ([plugin guide](docs/guides/strategy-plugins.md));
   - every order goes through `execution/risk.py`; no broker calls from strategies or API handlers;
   - never log or return secrets; credentials are write-only;
   - migrations are append-only; money is `Decimal`/decimal strings; time goes through `clock.py`.
4. Update the docs in the same change (API reference ↔ OpenAPI is checked by a contract test; record costly decisions as
   an [ADR](docs/architecture/decisions/README.md); add a `CHANGELOG.md` entry).
5. Live-trading changes: add a negative test for every new gate and drive the path against `testing/fake_dhan.py`.
