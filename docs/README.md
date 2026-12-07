# Documentation

Docs are code: they live in the repo, change in the same commit as the behaviour they describe, and are checked by
contract tests where possible (API reference ↔ OpenAPI, plugin quality bar ↔ `backend/tests/test_plugin_contract.py`).

| Section | Document | Read it when |
|---|---|---|
| **Project** | [status](project/status.md) | you need to know what is built, verified and still open |
| | [roadmap](project/roadmap.md) | you want milestones, acceptance criteria and evidence |
| | [frontend improvement plan](project/frontend-improvement-plan.md) | you work on the dashboard UI (35 audited items, phased) |
| | [quant system requirements](project/quant-system-requirements.md) | you work on signals, sleeves, research or validation (draft, M17+) |
| | [signal research workflow](research/README.md) | you test or accept a signal (`algod signal-test`) |
| | [plan: NIFTY credit spreads (M22)](research/plan-fno-credit-spread.md) | you work on the F&O sleeve's first strategy |
| | [commands](operations/commands.md) | you want to start the app, check the database, or fetch market data (`make help`) |
| **Architecture** | [overview](architecture/overview.md) | you are changing how components fit together |
| | [data model](architecture/data-model.md) | you are touching the SQLite schema or artifacts |
| | [decisions (ADRs)](architecture/decisions/README.md) | you wonder *why* it is built this way |
| **API** | [reference](api/reference.md) | you call or change an `/api/v1` endpoint or the RT-01 stream |
| **Guides** | [dashboard](guides/dashboard.md) | you use or change a UI page |
| | [strategy plugins](guides/strategy-plugins.md) | you write a strategy |
| | [trading primer](guides/trading-primer.md) | you need the domain background (costs, validation, failure modes) |
| **Operations** | [runbook](operations/runbook.md) | you run the platform, go live, or respond to an incident |
| **Development** | [conventions](development/conventions.md) | you write code |
| | [testing](development/testing.md) | you run or add tests |
| **Reference** | [Dhan integration](reference/dhan-integration.md) | you touch the broker adapter |
| | [Dhan API docs (vendored)](reference/dhan-api-docs.md) | you need Dhan's own documentation (third-party, unmodified) |

Repository-level files: [README](../README.md) · [CHANGELOG](CHANGELOG.md) · [CONTRIBUTING](CONTRIBUTING.md) ·
[SECURITY](SECURITY.md).
