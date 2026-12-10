# Documentation

Docs are code: they live in the repo, change in the same commit as the behaviour they describe, and are checked by
contract tests where possible (API reference ↔ OpenAPI, plugin quality bar ↔ `backend/tests/test_plugin_contract.py`).

| Section | Document | Read it when |
|---|---|---|
| **Project** | [status](project/status.md) | you need to know what is built, verified and still open |
| | [plan](project/plan.md) | you want what comes next: milestones, tasks, the strategy library, open questions |
| | [quant system requirements](project/quant-system-requirements.md) | you work on signals, sleeves, research or validation (draft, M17+) |
| | [signal research workflow](research/README.md) | you test or accept a signal (`algod signal-test`) |
| | [commands](operations/commands.md) | you want to start the app, check the database, or fetch market data (`make help`) |
| **Architecture** | [overview](architecture/overview.md) | you are changing how components fit together |
| | [data model](architecture/data-model.md) | you are touching the SQLite schema or artifacts |
| | [decisions (ADRs)](architecture/decisions/README.md) | you wonder *why* it is built this way |
| **API** | [reference](api/reference.md) | you call or change an `/api/v1` endpoint or the RT-01 stream |
| **Guides** | [dashboard](guides/dashboard.md) | you use or change a UI page |
| | [strategy plugins](guides/strategy-plugins.md) | you write a strategy |
| | [trading primer](guides/trading-primer.md) | you need the domain background (costs, validation, failure modes) |
| **Operations** | [runbook](operations/runbook.md) | you run the platform, go live, or respond to an incident |
| | [data commands](operations/data-commands.md), [how they work](operations/data-commands-details.md) | you fetch, check or back up market data, or want the diagrams of the data flow and the nightly job |
| **Development** | [conventions](development/conventions.md) | you write code |
| | [testing](development/testing.md) | you run or add tests |
| **Reference** | [Dhan integration](reference/dhan-integration.md) | you touch the broker adapter |
| | [Dhan API docs (vendored)](reference/dhan-api-docs.md) | you need Dhan's own documentation (third-party, unmodified) |

Repository-level files: [README](../README.md) · [CHANGELOG](CHANGELOG.md) · [CONTRIBUTING](CONTRIBUTING.md) ·
[SECURITY](SECURITY.md).
