#!/usr/bin/env bash
# Installs the CI test dependencies in PYTHON (default .venv/bin/python) if pytest is missing.
set -eu

status=0
check() {
  name=$1
  shift
  if "$@"; then printf 'OK   %s\n' "$name"; else printf 'FAIL %s\n' "$name"; status=1; fi
}

PY=${PYTHON:-.venv/bin/python}
if ! "$PY" -m pytest --version >/dev/null 2>&1; then
  check 'install CI test dependencies' "$PY" -m pip install -q -e '.[dev]'
fi
check 'CI tests (pytest)' "$PY" -m pytest -m 'not ollama' --cov-report=xml
if git grep -I -n -E 'sk-[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY' -- . ':!scripts/check_v1.sh' || git ls-files | grep -Eq '(^|/)\.env($|\.)'; then
  printf 'FAIL tracked secrets\n'; status=1
else printf 'OK   tracked secrets\n'; fi
check 'README Prova' grep -Eq '^## (Prova|Numeri|Valutazione|Evaluation)( |$)' README.md
check 'README Limiti' grep -Eq '^## Limiti( |$)' README.md
check 'make prova' make -n prova
printf 'exit code: %s\n' "$status"
exit "$status"
