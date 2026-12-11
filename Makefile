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

# --- open-data scouting (Wikidata via QLever + Getty ULAN); downloads go to data/ (git-ignored) ---
.PHONY: data distractors opendata-eval opendata opencall prova

data:
	$(PYTHON) -m agent.opendata fetch

distractors:
	$(PYTHON) -m agent.opendata fetch-distractors

opendata-eval:
	$(PYTHON) -m agent.opendata eval-match --no-distractors --out eval/opendata/match_results_pool_only.json
	$(PYTHON) -m agent.opendata eval-match
	$(PYTHON) -m agent.opendata eval-affinity
	$(PYTHON) -m agent.opendata eval-theme

opendata:
	$(PYTHON) -m agent.opendata all

BRIEF ?= briefs/example_open_call.md
opencall:
	$(PYTHON) -m agent.opendata opencall --brief $(BRIEF)

# one command for a first try on the Mac (setup + Ollama + data + queue), see docs/PROVA.md
prova:
	bash scripts/prova.sh $(BRIEF_PROVA)
