"""Minimal JSON client for a local Ollama server (stdlib only, no API keys)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

Transport = Callable[[str, dict[str, Any]], dict[str, Any]]


class LLMError(RuntimeError):
    """The model could not be reached or did not return valid JSON."""


def _http_post(url: str, body: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:200]
        raise LLMError(f"Ollama returned HTTP {error.code} for {url}: {detail}") from error
    except (urllib.error.URLError, OSError) as error:
        raise LLMError(f"cannot reach Ollama at {url} ({error}); is `ollama serve` running?") from error
    except json.JSONDecodeError as error:
        raise LLMError(f"Ollama sent a non-JSON HTTP body: {error}") from error
    if not isinstance(data, dict):
        raise LLMError("Ollama sent a JSON body that is not an object")
    return data


def ollama_available(base_url: str, model: str, timeout: float = 3.0) -> tuple[bool, str]:
    """Check that an Ollama server answers at ``base_url`` and has ``model`` pulled.

    Returns ``(ok, reason)``; never raises, so callers can skip LLM work cleanly.
    """
    url = base_url.rstrip("/") + "/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            tags = json.loads(response.read())
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as error:
        return False, f"Ollama not reachable at {base_url} ({error})"
    models = tags.get("models", []) if isinstance(tags, dict) else []
    names = {m.get("name") for m in models if isinstance(m, dict)}
    if model not in names and f"{model}:latest" not in names:
        return False, f"model {model!r} is not pulled (run: ollama pull {model})"
    return True, "ok"


class OllamaClient:
    """Calls ``/api/generate`` with ``format: json``. ``transport`` is injectable for tests.

    Decoding is greedy (``temperature 0``) with a fixed ``seed`` so runs are as
    reproducible as the backend allows.
    """

    def __init__(
        self,
        model: str = "qwen2.5-coder:7b",
        base_url: str = "http://localhost:11434",
        transport: Transport | None = None,
        *,
        think: bool = False,
        seed: int = 0,
    ) -> None:
        self.model = model
        self.think = think
        self.seed = seed
        self.url = base_url.rstrip("/") + "/api/generate"
        self._post = transport or _http_post

    def generate_json(self, prompt: str) -> dict[str, Any]:
        """Send ``prompt`` and return the model's reply parsed as a JSON object.

        Raises :class:`LLMError` when the server is unreachable or the reply is
        not a JSON object.
        """
        body = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "think": self.think,
            "format": "json",
            "options": {"temperature": 0, "seed": self.seed},
        }
        reply = self._post(self.url, body)
        try:
            data = json.loads(reply["response"])
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise LLMError(f"model did not return JSON: {reply!r:.200}") from error
        if not isinstance(data, dict):
            raise LLMError("model returned JSON that is not an object")
        return data
