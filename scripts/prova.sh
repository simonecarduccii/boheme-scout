#!/usr/bin/env bash
# Prova di Bohème Scout sul Mac: setup (venv, Ollama, dati) e coda per un bando.
# Uso:  bash scripts/prova.sh [file-del-bando]   (predefinito: il bando GFI 2027 in briefs/)
# Sola lettura: scarica dati pubblici in data/ (git-ignored), non invia nulla a nessuno.
set -euo pipefail
cd "$(dirname "$0")/.."

BRIEF="${1:-briefs/gfi_2027_reti_networks.md}"
PY="${PYTHON:-.venv/bin/python}"

step() { printf '\n== %s\n' "$*"; }

step "1/5 Ambiente Python"
if [ ! -x "$PY" ]; then
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
    || { echo "Serve Python 3.10 o più recente: brew install python"; exit 1; }
  python3 -m venv .venv
  PY=.venv/bin/python
fi
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet -e .

step "2/5 Ollama (embeddings locali, nomic-embed-text)"
if ! command -v ollama >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    brew install ollama
  else
    echo "Ollama non c'è: installalo da https://ollama.com/download (oppure continuo con le sole parole chiave)."
  fi
fi
if command -v ollama >/dev/null 2>&1; then
  if ! curl -s -m 2 http://localhost:11434/api/tags >/dev/null; then
    (ollama serve >/dev/null 2>&1 &)
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      curl -s -m 2 http://localhost:11434/api/tags >/dev/null && break
      sleep 1
    done
  fi
  ollama pull nomic-embed-text >/dev/null
  echo "Ollama pronto."
fi

step "3/5 Dati pubblici (Wikidata via QLever, Getty ULAN): solo la prima volta"
if [ ! -s data/raw/wikidata_artists.jsonl ] || [ ! -s data/raw/ulan_records.jsonl ]; then
  echo "Primo download: 1 richiesta al secondo per sito, circa 10 minuti. Le volte dopo usa la cache in data/."
  "$PY" -m agent.opendata fetch --ulan-sample 300
else
  echo "Dati già presenti in data/raw (per riscaricarli: make data)."
fi

step "4/5 Modello di identificazione (data/derived): solo la prima volta"
if [ ! -s data/derived/matcher_model.json ]; then
  echo "Modello non ancora calcolato: lo calcolo adesso, circa 1-2 minuti, tutto in locale."
  "$PY" -m agent.opendata eval-match
else
  echo "Modello già presente in data/derived."
fi

step "5/5 Coda per il bando: $BRIEF"
"$PY" -m agent.opendata opencall --brief "$BRIEF"

QUEUE=$(ls -td data/out/opencall/*/ | head -1)
echo
echo "Coda da leggere: ${QUEUE}review_queue.md"
if [ -z "${PROVA_NO_OPEN:-}" ] && command -v open >/dev/null 2>&1; then
  open "${QUEUE}review_queue.md"
fi
