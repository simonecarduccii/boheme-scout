"""Semantic similarity between a brief and artists' texts, with Ollama's ``nomic-embed-text`` (local, free).

nomic-embed-text expects task prefixes: ``search_query:`` for the brief and
``search_document:`` for the texts. Each artist text is split into sentences; the
artist's similarity is the best sentence's cosine, and that sentence is quoted as
the reason. Vectors are cached in ``data/derived/embeddings/`` (git-ignored).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

DEFAULT_URL = "http://localhost:11434"
DEFAULT_MODEL = "nomic-embed-text"

Transport = Callable[[str, dict[str, object]], dict[str, object]]


class EmbeddingError(RuntimeError):
    """Ollama is not reachable or the model is missing."""


def http_transport(url: str, payload: dict[str, object]) -> dict[str, object]:  # pragma: no cover - real Ollama
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data: dict[str, object] = json.loads(response.read())
            return data
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise EmbeddingError(f"Ollama not reachable at {url}: {error}") from error


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def sentences(text: str, *, min_chars: int = 25, max_sentences: int = 25) -> list[str]:
    parts = re.split(r"(?<=[.!?;])\s+|\n+", text)
    return [" ".join(p.split()) for p in parts if len(p.strip()) >= min_chars][:max_sentences]


class OllamaEmbedder:
    def __init__(
        self,
        *,
        url: str = DEFAULT_URL,
        model: str = DEFAULT_MODEL,
        cache_dir: Path | None = None,
        transport: Transport = http_transport,
        batch: int = 64,
    ) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.cache_dir = cache_dir
        self._transport = transport
        self.batch = batch
        self._memory: dict[str, list[float]] = {}
        self.calls = 0

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.model}\n{text}".encode()).hexdigest()

    def _load(self, key: str) -> list[float] | None:
        if key in self._memory:
            return self._memory[key]
        if self.cache_dir is not None:
            path = self.cache_dir / key[:2] / f"{key}.json"
            if path.exists():
                vector: list[float] = json.loads(path.read_text())
                self._memory[key] = vector
                return vector
        return None

    def _store(self, key: str, vector: list[float]) -> None:
        self._memory[key] = vector
        if self.cache_dir is not None:
            path = self.cache_dir / key[:2] / f"{key}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(vector))

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        keys = [self._key(t) for t in texts]
        missing = [(k, t) for k, t in zip(keys, texts, strict=True) if self._load(k) is None]
        unique = list(dict(missing).items())
        for start in range(0, len(unique), self.batch):
            chunk = unique[start : start + self.batch]
            self.calls += 1
            reply = self._transport(f"{self.url}/api/embed", {"model": self.model, "input": [t for _, t in chunk]})
            vectors = reply.get("embeddings")
            if not isinstance(vectors, list) or len(vectors) != len(chunk):
                raise EmbeddingError(f"unexpected reply from Ollama ({self.model}): {str(reply)[:200]}")
            for (key, _), vector in zip(chunk, vectors, strict=True):
                self._store(key, [float(x) for x in vector])
        return [self._load(k) or [] for k in keys]


@dataclass(frozen=True)
class Similarity:
    raw: float  # best sentence cosine
    score: float  # rescaled to [0, 1] within the candidate set
    snippet: str


# Generic artist descriptions: a sentence only counts as theme evidence if it is closer
# to the brief than all of these (they say "who", not "what the work is about").
GENERIC_ANCHORS = (
    "Italian photographer",
    "Italian photographer and director",
    "Italian visual artist, photographer and activist",
    "American painter and sculptor",
    "German video artist and filmmaker",
    "contemporary artist",
    "artista italiano",
    "fotografa e regista italiana",
    "pittore e scultore italiano",
    "She studied at the Academy of Fine Arts and lives and works in Milan.",
    "Nata a Roma, vive e lavora a Berlino.",
    "His work has been exhibited in galleries and museums in Europe and the United States.",
)


def brief_similarities(
    embedder: OllamaEmbedder,
    query: str,
    texts: Mapping[str, str],
    *,
    anchors: Sequence[str] = GENERIC_ANCHORS,
    span: float = 0.15,
) -> dict[str, Similarity]:
    """Best-sentence cosine per artist, calibrated against generic anchor sentences.

    Raw cosines of nomic-embed-text sit in a narrow band and short, generic texts
    ("Italian photographer") already reach about 0.6 for any art brief. The score is
    therefore ``(cosine - max anchor cosine) / span``, clipped to [0, 1]: 0 means "no
    closer to the theme than a generic bio", 1 means ``span`` above that.
    """
    query_vec = embedder.embed([f"search_query: {query}"])[0]
    anchor_vecs = embedder.embed([f"search_document: {a}" for a in anchors]) if anchors else []
    floor = max((cosine(query_vec, v) for v in anchor_vecs), default=0.0)
    per_artist: dict[str, list[str]] = {key: sentences(text) or ([text] if text else []) for key, text in texts.items()}
    flat = [s for parts in per_artist.values() for s in parts]
    vectors = dict(zip(flat, embedder.embed([f"search_document: {s}" for s in flat]), strict=True))
    out: dict[str, Similarity] = {}
    for key, parts in per_artist.items():
        scored = [(cosine(query_vec, vectors[s]), s) for s in parts]
        if scored:
            value, snippet = max(scored)
            out[key] = Similarity(value, min(1.0, max(0.0, (value - floor) / span)), snippet)
    return out
