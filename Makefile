.PHONY: doctor typecheck help setup demo app app-dev api api-dev ui ui-test e2e algod db-init db-status db-shell db-backup verify verify-all lint test ui-lint ui-build

PYTHON := .venv/bin/python
RUFF := .venv/bin/ruff
PYTEST := .venv/bin/pytest

help:
	@echo "App"
	@echo "  make setup        Install everything (Python venv + packages, frontend packages)  - first time only"
	@echo "  make demo         Try the app with no Dhan account: fake broker, seeded throwaway data -> http://localhost:5174"
	@echo "  make app          Start backend + frontend together (Ctrl-C stops both) -> http://localhost:5173"
	@echo "  make api          Start only the backend (Python API)   -> http://localhost:8000/docs"
	@echo "  make app-dev      Like app, but the backend restarts on every backend/src/ save (coding only:"
	@echo "  make api-dev        a restart stops all running deployments - never with live trading)"
	@echo "  make ui           Start only the frontend (dashboard)   -> http://localhost:5173"
	@echo "Database"
	@echo "  make db-init      Create / upgrade the database (the API also does this on start)"
	@echo "  make db-status    Show database size, schema version and NSE download progress"
	@echo "  make db-shell     Open an SQL prompt on the database (type .quit to leave)"
	@echo "  make db-backup    Back up the database and config, and check the backup restores"
	@echo "Checks"
	@echo "  make verify       Lint + backend tests (before every commit)"
	@echo "  make verify-all   verify + frontend lint + build (before merging)"
	@echo "  make ui-test      Frontend unit tests"
	@echo "  make e2e          Browser tests (starts its own fake-broker stack)"
	@echo "CLI"
	@echo "  make algod ARGS=\"option-spreads --underlying NIFTY BANKNIFTY\""
	@echo "                   Run any algod command from any shell (bash, zsh, Nushell) - no venv activation needed"
	@echo "Market data"
	@echo "  make data-help    List the data commands (update, nse, dhan, releases, universe, check)"

# --- App -----------------------------------------------------------------------------------------------------------

setup:
	test -d .venv || python3 -m venv .venv
	.venv/bin/pip install -e "./backend[dashboard,dev,live]"
	cd frontend && pnpm install

# A restart marks every active deployment `stopped` (never auto-resumes), so auto-reload is opt-in: never run the
# *-dev targets while paper sessions you want to count or live deployments are running.
UVICORN := .venv/bin/uvicorn algo_dashboard.api:app --host 127.0.0.1 --port 8000
RELOAD := --reload --reload-dir backend/src

api:
	$(UVICORN)

api-dev:
	$(UVICORN) $(RELOAD)

ui:
	cd frontend && pnpm run dev

# The seeded e2e stack on its own ports, so it never collides with (or drives) a real `make app`. It runs in a temp
# folder: the repo's `.env` is never read, and every DhanClient is the in-process fake.
demo:
	@echo "demo: fake Dhan, throwaway data -> http://localhost:5174  -  Ctrl-C stops it"
	@bash -c 'trap "kill 0" EXIT; $(PYTHON) backend/scripts/e2e_server.py 8100 & \
	  (cd frontend && VITE_API_TARGET=http://127.0.0.1:8100 VITE_DEV_PORT=5174 pnpm run dev); wait'

app:
	@echo "backend http://localhost:8000/docs  -  frontend http://localhost:5173  -  Ctrl-C stops both"
	@bash -c 'trap "kill 0" EXIT; $(UVICORN) & (cd frontend && pnpm run dev); wait'

app-dev:
	@echo "backend auto-reloads on backend/src/ saves (stops running deployments) - frontend http://localhost:5173"
	@bash -c 'trap "kill 0" EXIT; $(UVICORN) $(RELOAD) & (cd frontend && pnpm run dev); wait'

ui-test:
	cd frontend && pnpm test

e2e:
	cd frontend && pnpm run test:e2e

# Any algod command through the venv, so it works from any shell (Nushell has no activate script for a stdlib venv).
# ARGS is word-split by bash: quote multi-word values inside it, e.g. ARGS='index-close-check --index "Nifty Bank"'.
algod:
	@.venv/bin/algod $(or $(ARGS),--help)

# --- Database --------------------------------------------------------------------------------------------------------

DB := data/algo.db

db-init:
	.venv/bin/algod db-init

db-status:
	@.venv/bin/algod db-init > /dev/null
	@echo "database: $(DB) ($$(du -h $(DB) | cut -f1))"
	@sqlite3 $(DB) "SELECT 'schema version: ' || MAX(version) FROM schema_migrations;"
	@sqlite3 $(DB) "SELECT 'tables: ' || COUNT(*) FROM sqlite_master WHERE type='table';"
	@echo "NSE files downloaded, by status:"
	@sqlite3 -header -column $(DB) "SELECT dataset, status, COUNT(*) AS days, MIN(trade_date) AS first, MAX(trade_date) AS last FROM nse_ingests GROUP BY 1, 2;"

db-shell:
	sqlite3 -header -column $(DB)

db-backup:
	.venv/bin/algod backup --restore-check

lint:
	$(RUFF) check backend/src backend/tests

test:
	$(PYTEST) -q backend/tests

ui-lint:
	cd frontend && pnpm run lint

ui-build:
	cd frontend && pnpm run build

verify: lint test

verify-all: verify ui-lint ui-build

# --- Market data (docs/operations/commands.md) ------------------------------------------------------------------
# Every command is safe to re-run: stored days are skipped, failed or missing days are retried.
# Output is shown on screen and saved to data/logs/<command>-<date>.log. The Mac is kept awake while a command runs.
# Each target runs every step even if one fails (`trap ERR` notes it) and then exits non-zero, so a failed step
# is never reported as success; pipefail keeps that exit code through tee.
# macOS ships GNU Make 3.81, which ignores .SHELLFLAGS: pipefail goes in SHELL itself (newer makes read both).
SHELL := /bin/bash -o pipefail
.SHELLFLAGS := -o pipefail -c
export PYTHONUNBUFFERED := 1

.PHONY: data-help data-update data-nse data-dhan data-releases data-universe data-check data-fno data-fno-backfill data-bars-backfill data-everything

ALGOD := .venv/bin/algod
TODAY := $(shell date +%F)
TOMORROW := $(shell date -v+1d +%F 2>/dev/null || date -d tomorrow +%F)
WEEK_AGO := $(shell date -v-7d +%F 2>/dev/null || date -d "7 days ago" +%F)
MONTH_AGO := $(shell date -v-30d +%F 2>/dev/null || date -d "30 days ago" +%F)
AWAKE := $(shell command -v caffeinate >/dev/null 2>&1 && echo caffeinate -is)
LOG = data/logs/$@-$(TODAY).log
NSE_DAILY := bhavcopy fo_ban participant_oi index_close delivery_mto
INDICES := NIFTY:13 BANKNIFTY:25 INDIAVIX:21
STOCKS = $$($(ALGOD) dhan-ids nifty500)
IDX := --segment IDX_I --instrument INDEX
EQ := --segment NSE_EQ --instrument EQUITY

data-help:
	@echo "make data-update      Top up everything for the last week (any evening after 22:00 IST)   ~10 min"
	@echo "make data-nse         NSE archives, full history from 1995 (resumes where it stopped)      ~10 h"
	@echo "make data-dhan        Dhan prices: indices + NIFTY 500, daily (full) + 5-minute (5 years)  ~1-2 h"
	@echo "                      (first refreshes the Dhan instrument list: ids change with EQ<->BE)"
	@echo "                      (both then run nse-prices: past members from NSE, Dhan repairs)      ~1 min"
	@echo "make data-releases    NSE Indices press releases since 2005 (index membership changes)    ~6 h"
	@echo "make data-universe    Refresh NIFTY 500 list + Dhan ids; redraft, apply corrections, check ~1 min"
	@echo "make data-check       Quality, holiday, closing-price and M25 dataset checks -> data/reports/ ~3 min"
	@echo "make data-fno         NSE F&O bhavcopies; expiry rules, lot sizes, settlement vs NSE (M19) ~10 min"
	@echo "make data-fno-backfill UL=NIFTY  1-min options, every session, ATM±10, CE+PE (M25)    ~5 h/run; RATE=2.5 in market hours"
	@echo "                      95,000 requests a day; one underlying a night; re-run to resume"
	@echo "make data-bars-backfill  5-min bars for every point-in-time NIFTY 500 member (L09/L10)       ~1-3 h; resumable"
	@echo "make data-everything  data-nse, data-dhan, data-releases one after another, then data-check"

data-update:
	@mkdir -p data/logs
	$(AWAKE) bash -c 'rc=0; trap "rc=1" ERR; \
	  $(ALGOD) nse-fetch $(NSE_DAILY) --days 7; \
	  $(ALGOD) data-sync --once; \
	  $(ALGOD) nse-prices; \
	  $(ALGOD) constituents-scan --from $(MONTH_AGO) --to $(TODAY); exit $$rc' 2>&1 | tee -a $(LOG)
	@echo "done - log: $(LOG)"

data-nse:
	@mkdir -p data/logs
	$(AWAKE) bash -c 'rc=0; trap "rc=1" ERR; \
	  $(ALGOD) nse-fetch index_close --from 2012-06-01 --to $(TODAY); \
	  $(ALGOD) nse-fetch participant_oi --from 2012-01-01 --to $(TODAY); \
	  $(ALGOD) nse-fetch bhavcopy --from 2019-10-01 --to $(TODAY); \
	  $(ALGOD) nse-fetch delivery_mto --from 2002-01-01 --to $(TODAY); \
	  $(ALGOD) nse-fetch fo_ban --from 2008-01-01 --to $(TOMORROW); \
	  $(ALGOD) nse-fetch bhavcopy_legacy --from 1995-01-01 --to 2024-07-05; \
	  $(ALGOD) nse-fetch fo_bhavcopy_legacy --from 2011-01-01 --to 2024-07-05; \
	  $(ALGOD) nse-fetch fo_bhavcopy --from 2024-07-08 --to $(TODAY); \
	  $(ALGOD) fut-continuous --underlying NIFTY; exit $$rc' 2>&1 | tee -a $(LOG)
	@echo "done - log: $(LOG)"

data-dhan:
	@mkdir -p data/logs
	$(AWAKE) bash -c 'rc=0; trap "rc=1" ERR; \
	  $(ALGOD) instruments --segment NSE_EQ; \
	  $(ALGOD) fetch-history --symbols $(INDICES) $(IDX) --from 1990-01-01; \
	  $(ALGOD) fetch-history --symbols $(INDICES) $(IDX) --timeframe 5m --from 2000-01-01; \
	  $(ALGOD) fetch-history --symbols $(STOCKS) $(EQ) --from 1990-01-01; \
	  $(ALGOD) fetch-history --symbols $(STOCKS) $(EQ) --timeframe 5m --from 2000-01-01; \
	  $(ALGOD) nse-prices; exit $$rc' 2>&1 | tee -a $(LOG)
	@echo "done - log: $(LOG)"

data-releases:
	@mkdir -p data/logs
	$(AWAKE) $(ALGOD) constituents-scan --from 2005-01-01 --to $(TODAY) 2>&1 | tee -a $(LOG)
	@echo "done - log: $(LOG)"

data-universe:
	@mkdir -p data/logs
	bash -c 'rc=0; trap "rc=1" ERR; \
	  $(ALGOD) instruments --segment NSE_EQ; \
	  $(ALGOD) constituents-snapshot nifty500; \
	  $(ALGOD) dhan-ids nifty500 > /dev/null; \
	  $(ALGOD) constituents-extract nifty500 --names "Nifty 500" "CNX 500" "S&P CNX 500"; \
	  $(ALGOD) constituents-check nifty500; \
	  if [ -f data/nse/constituents/nifty500/corrections.csv ]; then \
	    $(ALGOD) constituents-apply nifty500 && $(ALGOD) constituents-check nifty500 --file changes.csv; \
	  fi; \
	  $(ALGOD) constituents-snapshot nifty50; \
	  $(ALGOD) constituents-extract nifty50 --names "Nifty 50" "CNX Nifty" "S&P CNX Nifty"; \
	  $(ALGOD) constituents-apply nifty50 && $(ALGOD) constituents-check nifty50 --file changes.csv; \
	  $(ALGOD) constituents-build nifty50 --from 2011-03-01; exit $$rc' 2>&1 | tee -a $(LOG)

data-check:
	@mkdir -p data/reports
	bash -c 'rc=0; trap "rc=1" ERR; \
	  for ds in bhavcopy bhavcopy_legacy delivery_mto fo_ban participant_oi index_close fo_bhavcopy_legacy fo_bhavcopy; do \
	    $(ALGOD) nse-report $$ds --from 1995-01-01 --to $(TODAY); done; \
	  echo "== holidays derived from the NSE archive"; \
	  $(ALGOD) nse-holidays --from 2001-01-01 --to $(TODAY); \
	  $(ALGOD) index-close-check --symbol NIFTY --from 2012-06-01 --to $(TODAY); \
	  $(ALGOD) index-close-check --symbol BANKNIFTY --index "Nifty Bank" "CNX Bank" "Bank Nifty" --from 2012-06-01 --to $(TODAY); \
	  echo "== M25 datasets: continuous NIFTY future (gaps), NIFTY 50 point-in-time change log, freshness (margins, events, calendar)"; \
	  $(ALGOD) fut-continuous --underlying NIFTY; \
	  $(ALGOD) constituents-check nifty50 --file changes.csv; \
	  $(ALGOD) data-health; exit $$rc' \
	  2>&1 | tee data/reports/data-check-$(TODAY).txt
	@echo "report: data/reports/data-check-$(TODAY).txt"

data-fno:
	@mkdir -p data/reports data/logs
	$(AWAKE) bash -c 'rc=0; trap "rc=1" ERR; 	  $(ALGOD) fo-reference-check --underlying NIFTY BANKNIFTY --from 2021-12-01 --to $(TODAY) --fetch --expiry-days; 	  $(ALGOD) fno-expiry-check --underlying NIFTY --from 2021-12-01 --to $(TODAY); 	  $(ALGOD) fno-expiry-check --underlying BANKNIFTY --from 2021-12-01 --to $(TODAY); 	  $(ALGOD) fno-coverage --underlying NIFTY; 	  $(ALGOD) fno-coverage --underlying BANKNIFTY; exit $$rc' 2>&1 | tee -a $(LOG)
	@echo "reports: data/reports/fo-reference-check-$(TODAY).json (settled.nse_only / rules_only / settled_lots.mismatches must be empty)"
	@echo "         data/reports/fno-coverage-<UL>-$(TODAY).json (series written >= 99 %; probes below 95 % listed)"

UL ?= NIFTY
data-fno-backfill:
	@mkdir -p data/logs
	$(ALGOD) fno-backfill --underlying $(UL) --dry-run
	$(AWAKE) $(ALGOD) fno-backfill --underlying $(UL) $(if $(RATE),--rate $(RATE)) 2>&1 | tee -a $(LOG)
	@echo "log: $(LOG); per-run summaries: data/logs/fno-backfill-$(UL)-*.json"

UNIVERSE ?= nifty500-pit
TF ?= 5m
data-bars-backfill:
	@mkdir -p data/logs
	$(ALGOD) bars-backfill --universe $(UNIVERSE) --timeframe $(TF) --dry-run
	$(AWAKE) $(ALGOD) bars-backfill --universe $(UNIVERSE) --timeframe $(TF) 2>&1 | tee -a $(LOG)
	@echo "log: $(LOG); per-run summaries: data/logs/bars-backfill-$(TF)-*.json"

data-everything: data-nse data-dhan data-releases data-check

# Advisory health score (security/lint/complexity/structure/zen); not part of verify
doctor:
	.venv/bin/python-doctor backend --verbose --no-cache

# Advisory type check (baseline 261 errors; not part of verify)
typecheck:
	cd backend && ../.venv/bin/mypy
