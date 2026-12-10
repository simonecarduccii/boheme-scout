PYTHON ?= python

.PHONY: install test lint typecheck check bench bench-offline

install:
	$(PYTHON) -m pip install -e '.[dev]'
	$(PYTHON) -m playwright install chromium

test:
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .

typecheck:
	$(PYTHON) -m mypy

check: lint typecheck test

bench:
	$(PYTHON) -m bench

bench-offline:
	$(PYTHON) -m bench --offline-only
