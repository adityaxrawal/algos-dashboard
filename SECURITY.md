# Security

Personal trading platform; it can place real-money orders when `LIVE_TRADING_ENABLED=true`.

- **Secrets** live in `.env` / the OS environment only, are never committed (`.gitignore`), never returned by the API
  (credentials are write-only; responses show masked ids) and are redacted from logs and error messages
  (`errors.sanitize_text`). Browser tests and the e2e server never read `.env`.
- **Network**: the API binds to loopback by default; set `ALGO_API_TOKEN` to require a token on every non-GET request and
  on the WebSocket. CORS is restricted to the Vite dev origin.
- **Broker**: Dhan requires a whitelisted static IP for orders; live start refuses if the machine's IP is not registered.
- **Live safety**: typed confirmations, one-time tokens, minimum-size caps, kill switch layers and an audit log of every
  live action — see [ADRs 0003–0005](docs/architecture/decisions/README.md) and the [runbook](docs/operations/runbook.md).
- **Dependencies**: `pip-audit` and `npm audit` run in CI (advisory).
- **Reporting a vulnerability**: contact the repository owner privately; do not open a public issue with details or
  credentials.
