"""Affinity with an editorial line, with readable reasons; plus a popularity baseline.

The editorial profile is a JSON file (see ``profiles/example.json``). The real
Bohème profile stays out of the repo (``profiles/*.local.json`` is git-ignored).

Score = weighted mean of components in [0, 1]:

* ``media``      occupations (strong) or description (weaker) mention a medium of interest;
* ``place``      citizenship / nationality / birthplace / description mention a place of interest;
* ``generation`` birth year inside the profile's range, fading linearly outside it;
* ``network``    a gallery, exhibition, movement or group whose name matches the profile's keywords;
* ``theme``      the description, roles or relations mention a theme keyword, or (with embeddings)
                 the artist's text is semantically close to the brief (see ``embeddings.py``).

Each component that contributes produces one human-readable reason.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .merge import ArtistProfile

COMPONENTS = ("media", "place", "generation", "network", "theme")


@dataclass(frozen=True)
class Facet:
    label: str
    keywords: tuple[str, ...]
    weight: float = 1.0

    def hits(self, text: str) -> bool:
        low = text.lower()
        return any(k in low for k in self.keywords)


@dataclass
class EditorialProfile:
    name: str
    statement: str = ""
    weights: dict[str, float] = field(
        default_factory=lambda: {"media": 0.4, "place": 0.3, "generation": 0.2, "network": 0.1}
    )
    media: list[Facet] = field(default_factory=list)
    places: list[Facet] = field(default_factory=list)
    born_from: int | None = None
    born_to: int | None = None
    soft_years: int = 10
    network_keywords: tuple[str, ...] = ()
    theme_keywords: tuple[str, ...] = ()
    exclude_deceased: bool = True
    min_score: float = 0.0
    reference_artists: tuple[str, ...] = ()  # editors' past picks (record keys), used only for evaluation

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EditorialProfile:
        def facets(items: list[dict[str, Any]]) -> list[Facet]:
            return [
                Facet(str(i["label"]), tuple(str(k).lower() for k in i["keywords"]), float(i.get("weight", 1.0)))
                for i in items
            ]

        generation = data.get("generation", {})
        weights = {k: float(v) for k, v in data.get("weights", {}).items()}
        unknown = set(weights) - set(COMPONENTS)
        if unknown:
            raise ValueError(f"unknown weight(s) in profile: {sorted(unknown)}")
        return cls(
            name=str(data["name"]),
            statement=str(data.get("statement", "")),
            weights=weights or cls("x").weights,
            media=facets(data.get("media", [])),
            places=facets(data.get("places", [])),
            born_from=generation.get("born_from"),
            born_to=generation.get("born_to"),
            soft_years=int(generation.get("soft_years", 10)),
            network_keywords=tuple(str(k).lower() for k in data.get("network", {}).get("keywords", [])),
            theme_keywords=tuple(str(k).lower() for k in data.get("theme", {}).get("keywords", [])),
            exclude_deceased=bool(data.get("exclude_deceased", True)),
            min_score=float(data.get("min_score", 0.0)),
            reference_artists=tuple(data.get("reference_artists", [])),
        )

    @classmethod
    def load(cls, path: Path) -> EditorialProfile:
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class AffinityResult:
    score: float
    components: dict[str, float]
    reasons: tuple[str, ...]


def _media(profile: EditorialProfile, artist: ArtistProfile) -> tuple[float, list[str]]:
    reasons: list[str] = []
    best = 0.0
    for facet in profile.media:
        via_role = [o for o in artist.occupations if facet.hits(o)]
        if via_role:
            best = max(best, facet.weight)
            reasons.append(f"works in {facet.label} (role: {via_role[0]})")
        elif artist.description and facet.hits(artist.description):
            best = max(best, 0.6 * facet.weight)
            reasons.append(f"described as working in {facet.label}")
    return best, reasons


def _place(profile: EditorialProfile, artist: ArtistProfile) -> tuple[float, list[str]]:
    fields = [
        ("citizenship", artist.countries),
        ("nationality", artist.nationalities),
        ("born in", [artist.birth_place] if artist.birth_place else []),
    ]
    best, reason = 0.0, ""
    for facet in profile.places:
        if facet.weight <= best:
            continue
        for label, values in fields:
            hit = next((v for v in values if facet.hits(v)), None)
            if hit:
                best, reason = facet.weight, f"{label}: {hit} ({facet.label})"
                break
        else:
            if artist.description and facet.hits(artist.description):
                best, reason = 0.6 * facet.weight, f"description mentions {facet.label}"
    return best, [reason] if reason else []


def _generation(profile: EditorialProfile, artist: ArtistProfile) -> tuple[float, list[str]]:
    year = artist.birth_year
    if year is None or (profile.born_from is None and profile.born_to is None):
        return 0.0, []
    low = profile.born_from if profile.born_from is not None else -10_000
    high = profile.born_to if profile.born_to is not None else 10_000
    if low <= year <= high:
        return 1.0, [f"born {year}, within the profile's generation"]
    distance = low - year if year < low else year - high
    value = max(0.0, 1.0 - distance / max(1, profile.soft_years))
    return value, [f"born {year}, {distance} year(s) outside the profile's generation"] if value > 0 else []


def _network(profile: EditorialProfile, artist: ArtistProfile) -> tuple[float, list[str]]:
    for rel in artist.relations:
        if any(k in rel.target_label.lower() for k in profile.network_keywords):
            return 1.0, [f"{rel.kind.replace('_', ' ')}: {rel.target_label}"]
    gallery = next((r for r in artist.relations if r.kind == "represented_by"), None)
    if gallery is not None:
        return 0.5, [f"represented by {gallery.target_label}"]
    return 0.0, []


def _theme(profile: EditorialProfile, artist: ArtistProfile, similarity: float | None) -> tuple[float, list[str]]:
    texts = [artist.description, *artist.occupations, *(r.target_label for r in artist.relations)]
    for keyword in profile.theme_keywords:
        hit = next((t for t in texts if t and keyword in t.lower()), None)
        if hit:
            return 1.0, [f"theme '{keyword}' in: {hit[:80]}"]
    if similarity is not None and similarity > 0:
        return similarity, [f"text close to the brief (semantic similarity {similarity:.2f})"]
    return 0.0, []


def score_affinity(
    profile: EditorialProfile,
    artist: ArtistProfile,
    *,
    use_network: bool = True,
    theme_similarity: float | None = None,
) -> AffinityResult:
    """``theme_similarity`` in [0, 1] comes from embeddings (optional); keyword hits on the theme win."""
    if profile.exclude_deceased and artist.death_year is not None:
        return AffinityResult(0.0, dict.fromkeys(COMPONENTS, 0.0), (f"excluded: died {artist.death_year}",))
    parts = {
        "media": _media(profile, artist),
        "place": _place(profile, artist),
        "generation": _generation(profile, artist),
        "network": _network(profile, artist) if use_network else (0.0, []),
        "theme": _theme(profile, artist, theme_similarity),
    }
    weights = {k: v for k, v in profile.weights.items() if use_network or k != "network"}
    total = sum(weights.values()) or 1.0
    score = sum(weights.get(k, 0.0) * parts[k][0] for k in COMPONENTS) / total
    reasons = tuple(r for k in COMPONENTS for r in parts[k][1])
    return AffinityResult(
        round(score, 4), {k: round(parts[k][0], 4) for k in COMPONENTS}, reasons or ("no criterion met",)
    )


def popularity_scores(artists: Sequence[ArtistProfile]) -> dict[str, float]:
    """Baseline: log-scaled Wikidata sitelinks (how many Wikipedias cover the artist)."""
    top = max((a.popularity for a in artists), default=0)
    scale = math.log1p(top) or 1.0
    return {a.id: math.log1p(a.popularity) / scale for a in artists}
