"""Review queue: a JSON file with a stable schema, for Notion and the Bohème admin to import.

This module only writes a file. It never talks to Notion or to the admin.
Schema: ``agent/opendata/review_queue.schema.json`` (``schema_version`` 1.0).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .affinity import EditorialProfile, ThemeEvidence, popularity_scores, score_affinity
from .merge import ArtistProfile

SCHEMA_VERSION = "1.0"
SCHEMA_PATH = Path(__file__).with_name("review_queue.schema.json")
STATUSES = ("pending", "approved", "rejected", "on_hold")


def queue_item(
    artist: ArtistProfile,
    profile: EditorialProfile,
    popularity: float,
    theme: ThemeEvidence | None = None,
    warnings: Sequence[tuple[str, str]] = (),
) -> dict[str, Any]:
    result = score_affinity(profile, artist, theme=theme)
    return {
        "id": artist.id,
        "name": artist.name,
        "sources": artist.sources,
        "score": result.score,
        "reasons": list(result.reasons),
        "reasons_it": list(result.reasons_it),
        "warnings": [en for en, _ in warnings],
        "warnings_it": [it for _, it in warnings],
        "status": "pending",
        "components": result.components,
        "popularity": round(popularity, 4),
        "details": {
            "birth_year": artist.birth_year,
            "countries": artist.countries,
            "occupations": artist.occupations[:10],
            "website": artist.website or None,
            "match_score": artist.match_score,
            "match_reasons": list(artist.match_reasons),
            "conflicts": artist.conflicts,
        },
    }


def build_queue(
    artists: Iterable[ArtistProfile],
    profile: EditorialProfile,
    *,
    limit: int = 200,
    generated_at: datetime | None = None,
    themes: Mapping[str, ThemeEvidence] | None = None,
    warnings: Mapping[str, Sequence[tuple[str, str]]] | None = None,
) -> dict[str, Any]:
    """``themes`` (long text, embedding similarity) and ``warnings`` (date checks) are keyed by artist id."""
    artists = list(artists)
    popularity = popularity_scores(artists)
    themes = themes or {}
    warnings = warnings or {}
    items = [queue_item(a, profile, popularity[a.id], themes.get(a.id), warnings.get(a.id, ())) for a in artists]
    items = [i for i in items if i["score"] > 0 and i["score"] >= profile.min_score]
    items.sort(key=lambda i: (-i["score"], -i["popularity"], i["id"]))
    stamp = (generated_at or datetime.now(timezone.utc)).replace(microsecond=0).isoformat()
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": stamp,
        "profile": profile.name,
        "items": items[:limit],
    }


def validate_queue(queue: dict[str, Any]) -> list[str]:
    """Light structural check (no third-party dependency); the JSON Schema file is the reference."""
    errors: list[str] = []
    for key in ("schema_version", "generated_at", "profile", "items"):
        if key not in queue:
            errors.append(f"missing top-level field: {key}")
    if queue.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    for n, item in enumerate(queue.get("items", [])):
        for key, kind in (("id", str), ("name", str), ("sources", list), ("score", (int, float)), ("reasons", list)):
            if not isinstance(item.get(key), kind):
                errors.append(f"items[{n}].{key} missing or wrong type")
        if item.get("status") not in STATUSES:
            errors.append(f"items[{n}].status must be one of {STATUSES}")
        for source in item.get("sources", []):
            if not {"source", "id", "url"} <= set(source):
                errors.append(f"items[{n}].sources entries need source, id, url")
    return errors


def write_queue(queue: dict[str, Any], path: Path) -> Path:
    errors = validate_queue(queue)
    if errors:
        raise ValueError("invalid review queue: " + "; ".join(errors[:5]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
