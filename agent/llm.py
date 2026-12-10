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
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (local Ollama)
            return json.loads(response.read())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise LLMError(f"Ollama request failed: {error}") from error


class OllamaClient:
    """Calls ``/api/generate`` with ``format: json``. ``transport`` is injectable for tests."""

    def __init__(
        self,
        model: str = "qwen2.5-coder:7b",
        base_url: str = "http://localhost:11434",
        transport: Transport | None = None,
        *,
        think: bool = False,
    ) -> None:
        self.model = model
        self.think = think
        self.url = base_url.rstrip("/") + "/api/generate"
        self._post = transport or _http_post

    def generate_json(self, prompt: str) -> dict[str, Any]:
        body = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "think": self.think,
            "format": "json",
            "options": {"temperature": 0},
        }
        reply = self._post(self.url, body)
        try:
            data = json.loads(reply["response"])
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise LLMError(f"model did not return JSON: {reply!r:.200}") from error
        if not isinstance(data, dict):
            raise LLMError("model returned JSON that is not an object")
        return data
