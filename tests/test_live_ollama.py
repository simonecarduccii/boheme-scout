"""Smoke test against a real local Ollama. Marked ``ollama``: skipped when the server or model is missing."""

from __future__ import annotations

import os

import pytest

from agent.llm import OllamaClient, ollama_available

MODEL = os.environ.get("BOHEME_OLLAMA_MODEL", "qwen3:8b")
URL = os.environ.get("BOHEME_OLLAMA_URL", "http://localhost:11434")

pytestmark = pytest.mark.ollama


def test_model_returns_a_json_object():
    ok, reason = ollama_available(URL, MODEL)
    if not ok:
        pytest.skip(reason)
    reply = OllamaClient(MODEL, URL).generate_json('Reply with the JSON object {"ok": true} and nothing else.')
    assert isinstance(reply, dict)
