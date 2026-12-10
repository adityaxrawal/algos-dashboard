# 0010 — `tests/` and `docs/` are tracked, and CI runs pytest

Supersedes [0008](0008-tests-and-docs-untracked.md).

**Context.** ADR 0008 recorded that `/tests/` and `/docs/` were gitignored, so CI could not run pytest. That stopped
being true on 2026-12-01: commit `4673926` tracked `tests/` and added a pytest step to CI, and commit `8baacf7` tracked
`docs/` because the API contract test reads `docs/api/reference.md`. `.gitignore` no longer lists either folder.

**Decision.** Both folders are tracked. The CI backend job runs `ruff check` and `pytest -q backend/tests` (together
the same gate as `make verify`), along with the import sweep, the strategy-agnostic check and the OpenAPI drift check.
`make verify` stays the local gate before each commit.

**Consequences.** Tests and docs have remote history and backup once pushed. A failing test fails CI on push and on a
pull request to `dev`. Ignoring either folder again would need a new ADR.
