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
