"""Does the brief's *theme* find the right artists? Held-out labels: Wikidata "genre" (P136).

Method (declared before running, nothing is fitted on these labels):

* Population: in-scope artists (visual artists born >= 1960) with an English Wikipedia
  article and at least one genre in :data:`GENRES` (a fixed list of visual-art genres
  with enough artists; music and film genres are left out).
* For each genre, the "brief" is ``"<genre label>: <genre description from Wikidata>"``.
  The scorers only see the Wikipedia lead; the P136 statement is the label.
* Systems: keyword baseline (the method used before embeddings: the genre's words
  as theme keywords, whole-word match in the text), ``nomic-embed-text``
  best-sentence cosine, the combination used by ``opencall`` (keyword 0.6 or
  calibrated similarity, whichever is higher), popularity (sitelinks) and random.
* Metrics per genre (AUC, average precision, P@10), then the macro mean over genres.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .affinity import keyword_at
from .embeddings import OllamaEmbedder, brief_similarities
from .eval_affinity import ranking_metrics
from .http import PoliteClient
from .wikidata import ENDPOINT, PREFIXES, SCOPE, qid, run_query
from .wikitext import collect_texts

GENRES = {
    "Q134307": "portrait",
    "Q557141": "public art",
    "Q191163": "landscape painting",
    "Q1622217": "figurative art",
    "Q212431": "installation art",
    "Q128115": "abstract art",
    "Q93204": "documentary film",
    "Q213156": "performance art",
    "Q1004": "comic",
}
GENERIC_WORDS = {"art", "arts", "film", "painting", "music"}

GENRE_QUERY = """SELECT ?item ?genre ?genreDesc ?article ?sitelinks WHERE {{
  {scope}
  VALUES ?genre {{ {values} }}
  ?item wdt:P136 ?genre .
  ?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> .
  OPTIONAL {{ ?genre schema:description ?genreDesc . FILTER(LANG(?genreDesc) = "en") }}
  OPTIONAL {{ ?item wikibase:sitelinks ?sitelinks }}
}}"""


def genre_keywords(label: str) -> tuple[str, ...]:
    words = [w for w in label.lower().split() if w not in GENERIC_WORDS]
    return tuple(dict.fromkeys([label.lower(), *words]))


def keyword_score(text: str, keywords: Sequence[str]) -> float:
    return float(any(keyword_at(text, k) >= 0 for k in keywords))


def evaluate_themes(
    texts: Mapping[str, str],
    genres_of: Mapping[str, set[str]],
    popularity: Mapping[str, int],
    descriptions: Mapping[str, str],
    embedder: OllamaEmbedder | None,
    *,
    min_positives: int = 5,
) -> dict[str, Any]:
    keys = sorted(texts)
    rng = random.Random(11)
    per_genre: dict[str, Any] = {}
    for gid, label in GENRES.items():
        labels = [int(gid in genres_of.get(k, set())) for k in keys]
        if sum(labels) < min_positives:
            continue
        query = f"{label}: {descriptions.get(gid, '')}".rstrip(": ")
        keywords = genre_keywords(label)
        kw = [keyword_score(texts[k], keywords) for k in keys]
        systems: dict[str, list[float]] = {
            "baseline_keywords": kw,
            "baseline_popularity": [float(popularity.get(k, 0)) for k in keys],
            "baseline_random": [rng.random() for _ in keys],
        }
        if embedder is not None:
            sims = brief_similarities(embedder, query, {k: texts[k] for k in keys})
            systems["embeddings"] = [sims[k].raw if k in sims else 0.0 for k in keys]
            systems["combined_opencall"] = [
                max(0.6 * kw_i, sims[k].score if k in sims else 0.0) for kw_i, k in zip(kw, keys, strict=True)
            ]
        per_genre[label] = {
            "positives": sum(labels),
            "query": query,
            "keywords": list(keywords),
            **{name: ranking_metrics(scores, labels, ks=(10,)) for name, scores in systems.items()},
        }
    names = sorted({n for g in per_genre.values() for n in g if isinstance(g[n], dict)})
    macro = {
        name: {
            metric: sum(g[name][metric] for g in per_genre.values()) / len(per_genre)
            for metric in ("auc", "average_precision", "precision_at_10")
        }
        for name in names
    } if per_genre else {}  # fmt: skip
    return {
        "method": __doc__.split("Method (declared before running, nothing is fitted on these labels):")[1].strip(),
        "population": len(keys),
        "genres": per_genre,
        "macro": macro,
    }


def collect_theme_data(
    client: PoliteClient, *, min_year: int = 1960, log: Callable[[str], None] = print
) -> tuple[dict[str, str], dict[str, set[str]], dict[str, int], dict[str, str]]:
    values = " ".join(f"wd:{g}" for g in GENRES)
    query = PREFIXES + GENRE_QUERY.format(scope=SCOPE.format(min_year=min_year), values=values)
    rows = run_query(client, query, ENDPOINT)
    genres_of: dict[str, set[str]] = {}
    popularity: dict[str, int] = {}
    descriptions: dict[str, str] = {}
    for row in rows:
        key = f"wikidata:{qid(row['item'])}"
        genres_of.setdefault(key, set()).add(qid(row["genre"]))
        popularity[key] = int(row["sitelinks"]) if row.get("sitelinks", "").isdigit() else 0
        if row.get("genreDesc"):
            descriptions[qid(row["genre"])] = row["genreDesc"]
    log(f"theme-eval: {len(genres_of)} artists with an English Wikipedia article and a listed genre")
    texts = collect_texts(client, [(k, "") for k in sorted(genres_of)], langs=("en",))
    usable = {k: t.text for k, t in texts.items() if t.source.startswith("Wikipedia")}
    log(f"theme-eval: {len(usable)} Wikipedia leads collected")
    return usable, genres_of, popularity, descriptions
