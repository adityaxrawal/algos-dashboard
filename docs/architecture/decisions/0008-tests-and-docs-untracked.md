# 0008 — `tests/` is untracked, so CI cannot run pytest

**Status: superseded by [0010](0010-tests-and-docs-tracked.md)** (both folders have been tracked since 2026-12-01).

**Context.** The owner's `.gitignore` keeps `/tests/` and `/docs/` local ("never tracked") and confirmed that again on
2026-12-01.

**Decision.** Keep that policy. CI runs everything that is tracked: lint, import sweep, strategy-agnostic check, OpenAPI
drift check, Vitest, build, Playwright (advisory dependency audits). `make verify` (pytest) is a local gate before commits.

**Consequences.** No remote history or backup for tests and docs — back them up. Revisit by removing the two ignore lines
and adding `make verify` to the CI backend job; nothing else needs to change.
