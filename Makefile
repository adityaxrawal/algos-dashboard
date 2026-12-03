.PHONY: verify verify-all lint test ui-build

PYTHON := .venv/bin/python
RUFF := .venv/bin/ruff
PYTEST := .venv/bin/pytest

lint:
	$(RUFF) check src tests

test:
	$(PYTEST) -q

ui-build:
	cd dashboard && npm run build

verify: lint test

verify-all: verify ui-build

# --- Market data (docs/operations/data-commands.md) ------------------------------------------------------------------
# Every command is safe to re-run: stored days are skipped, failed or missing days are retried.
# Output goes to data/logs/<command>-<date>.log. The Mac is kept awake while a command runs.

.PHONY: data-help data-update data-nse data-dhan data-releases data-universe data-check data-everything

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
	@echo "make data-releases    NSE Indices press releases since 2005 (index membership changes)    ~6 h"
	@echo "make data-universe    Refresh NIFTY 500 list + Dhan ids; redraft change log for review    ~1 min"
	@echo "make data-check       Quality, holiday and closing-price checks -> data/reports/           ~2 min"
	@echo "make data-everything  data-nse, data-dhan, data-releases one after another, then data-check"

data-update:
	@mkdir -p data/logs
	$(AWAKE) bash -c '\
	  $(ALGOD) nse-fetch $(NSE_DAILY) --days 7; \
	  $(ALGOD) fetch-history --symbols $(INDICES) $(IDX) --from $(WEEK_AGO); \
	  $(ALGOD) fetch-history --symbols $(INDICES) $(IDX) --timeframe 5m --from $(WEEK_AGO); \
	  $(ALGOD) fetch-history --symbols $(STOCKS) $(EQ) --from $(WEEK_AGO); \
	  $(ALGOD) fetch-history --symbols $(STOCKS) $(EQ) --timeframe 5m --from $(WEEK_AGO); \
	  $(ALGOD) constituents-scan --from $(MONTH_AGO) --to $(TODAY)' > $(LOG) 2>&1
	@echo "done - log: $(LOG)"

data-nse:
	@mkdir -p data/logs
	$(AWAKE) bash -c '\
	  $(ALGOD) nse-fetch index_close --from 2012-06-01 --to $(TODAY); \
	  $(ALGOD) nse-fetch participant_oi --from 2012-01-01 --to $(TODAY); \
	  $(ALGOD) nse-fetch bhavcopy --from 2019-10-01 --to $(TODAY); \
	  $(ALGOD) nse-fetch delivery_mto --from 2002-01-01 --to $(TODAY); \
	  $(ALGOD) nse-fetch fo_ban --from 2008-01-01 --to $(TOMORROW); \
	  $(ALGOD) nse-fetch bhavcopy_legacy --from 1995-01-01 --to 2024-07-05' > $(LOG) 2>&1
	@echo "done - log: $(LOG)"

data-dhan:
	@mkdir -p data/logs
	$(AWAKE) bash -c '\
	  $(ALGOD) fetch-history --symbols $(INDICES) $(IDX) --from 1990-01-01; \
	  $(ALGOD) fetch-history --symbols $(INDICES) $(IDX) --timeframe 5m --from 2000-01-01; \
	  $(ALGOD) fetch-history --symbols $(STOCKS) $(EQ) --from 1990-01-01; \
	  $(ALGOD) fetch-history --symbols $(STOCKS) $(EQ) --timeframe 5m --from 2000-01-01' > $(LOG) 2>&1
	@echo "done - log: $(LOG)"

data-releases:
	@mkdir -p data/logs
	$(AWAKE) $(ALGOD) constituents-scan --from 2005-01-01 --to $(TODAY) > $(LOG) 2>&1
	@echo "done - log: $(LOG)"

data-universe:
	@mkdir -p data/logs
	bash -c '\
	  $(ALGOD) instruments --segment NSE_EQ; \
	  $(ALGOD) constituents-snapshot nifty500; \
	  $(ALGOD) dhan-ids nifty500 > /dev/null; \
	  $(ALGOD) constituents-extract nifty500 --names "Nifty 500" "CNX 500" "S&P CNX 500"' 2>&1 | tee $(LOG)

data-check:
	@mkdir -p data/reports
	bash -c '\
	  for ds in bhavcopy bhavcopy_legacy delivery_mto fo_ban participant_oi index_close; do \
	    $(ALGOD) nse-report $$ds --from 1995-01-01 --to $(TODAY); done; \
	  echo "== holidays derived from the NSE archive"; \
	  $(ALGOD) nse-holidays --from 2001-01-01 --to $(TODAY); \
	  $(ALGOD) index-close-check --symbol NIFTY --from 2012-06-01 --to $(TODAY); \
	  $(ALGOD) index-close-check --symbol BANKNIFTY --index "Nifty Bank" "CNX Bank" "Bank Nifty" --from 2012-06-01 --to $(TODAY)' \
	  > data/reports/data-check-$(TODAY).txt 2>&1
	@echo "report: data/reports/data-check-$(TODAY).txt"

data-everything: data-nse data-dhan data-releases data-check
