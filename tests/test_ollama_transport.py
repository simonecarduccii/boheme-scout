"""The HTTP layer of the Ollama client, the availability probe and the hybrid extractor (no network)."""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any

import pytest

from agent import llm
from agent.extract import HybridExtractor
from agent.llm import LLMError, OllamaClient, ollama_available
from agent.observe import Observation


class FakeResponse(io.BytesIO):
    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def fake_urlopen(payload: Any = None, error: Exception | None = None):
    def urlopen(request: Any, timeout: float = 0) -> FakeResponse:
        if error is not None:
            raise error
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return FakeResponse(body)

    return urlopen


def test_http_post_returns_the_json_body(monkeypatch):
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen({"response": "{}"}))
    assert llm._http_post("http://ollama/api/generate", {"x": 1}) == {"response": "{}"}


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"error": urllib.error.URLError("connection refused")}, "is `ollama serve` running"),
        ({"error": urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b"model not found"))}, "HTTP 404"),
        ({"payload": b"<html>"}, "non-JSON"),
        ({"payload": [1, 2]}, "not an object"),
    ],
)
def test_http_post_errors_are_llm_errors(monkeypatch, kwargs, message):
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen(**kwargs))
    with pytest.raises(LLMError, match=message):
        llm._http_post("http://ollama/api/generate", {})


def test_client_sends_seed_and_rejects_missing_response():
    bodies: list[dict[str, Any]] = []
    client = OllamaClient(transport=lambda url, body: bodies.append(body) or {"no": "response"}, seed=7)
    with pytest.raises(LLMError, match="did not return JSON"):
        client.generate_json("hi")
    assert bodies[0]["options"] == {"temperature": 0, "seed": 7}


def test_ollama_available(monkeypatch):
    tags = {"models": [{"name": "qwen3:8b"}, {"name": "llama3:latest"}]}
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen(tags))
    assert ollama_available("http://o", "qwen3:8b") == (True, "ok")
    assert ollama_available("http://o", "llama3")[0]
    ok, reason = ollama_available("http://o", "mistral")
    assert not ok and "ollama pull mistral" in reason
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen(error=urllib.error.URLError("refused")))
    ok, reason = ollama_available("http://o", "qwen3:8b")
    assert not ok and "not reachable" in reason


def _client(reply: dict[str, Any]) -> OllamaClient:
    return OllamaClient(transport=lambda url, body: {"response": json.dumps(reply)})


def test_hybrid_trusts_json_ld_and_skips_the_model():
    person = {"@type": "Person", "name": "Luca Bianchi", "jobTitle": "Photographer", "homeLocation": "Turin"}
    page = Observation(url="https://w.example/luca", json_ld=[person])
    hybrid = HybridExtractor(_client({"artists": [{"name": "Someone Else"}]}))
    assert [c.name for c in hybrid.extract(page)] == ["Luca Bianchi"]
    assert hybrid.llm_calls == 0


def test_hybrid_keeps_the_profile_card_the_model_missed():
    page = Observation(
        url="https://w.example/marta",
        title="Marta Greco — Photography",
        meta={"og:type": "profile"},
        text="Photographer and video artist based in Turin.",
    )
    hybrid = HybridExtractor(_client({"artists": [{"name": "Ugo Neri", "medium": ["painter"]}]}))
    cards = hybrid.extract(page)
    assert [c.name for c in cards] == ["Marta Greco", "Ugo Neri"]
    assert cards[0].area == "Turin" and hybrid.llm_calls == 1
