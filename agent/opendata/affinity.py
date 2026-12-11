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
import re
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
    label_it: str = ""

    def __post_init__(self) -> None:
        if not self.label_it:
            object.__setattr__(self, "label_it", self.label)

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
                Facet(
                    str(i["label"]),
                    tuple(str(k).lower() for k in i["keywords"]),
                    float(i.get("weight", 1.0)),
                    str(i.get("label_it", "")),
                )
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
    reasons_it: tuple[str, ...] = ()


Reason = tuple[str, str]  # (English, Italian)

KIND_IT = {
    "represented_by": "rappresentata/o da",
    "exhibited_at": "ha esposto a",
    "member_of": "fa parte di",
    "movement": "movimento",
    "student_of": "allieva/o di",
    "collaborated_with": "ha collaborato con",
}


@dataclass(frozen=True)
class ThemeEvidence:
    """Long text about the work (e.g. a Wikipedia lead) and its similarity to the brief."""

    similarity: float | None = None  # [0, 1], from embeddings
    snippet: str = ""  # the sentence closest to the brief
    text: str = ""  # long text, searched for theme keywords
    source: str = ""  # e.g. "Wikipedia (it)"


def keyword_at(text: str, keyword: str) -> int:
    """Position of ``keyword`` as a whole word (plural endings allowed), or -1."""
    match = re.search(rf"(?<!\w){re.escape(keyword)}(?:s|es|i|e)?(?!\w)", text, flags=re.IGNORECASE)
    return match.start() if match else -1


def _sentence_with(text: str, at: int, width: int = 180) -> str:
    start = text.rfind(".", 0, at) + 1
    if at - start > width // 2:
        start = text.find(" ", at - width // 2) + 1
    end = text.find(".", at)
    end = len(text) if end == -1 else end + 1
    if end - at > width // 2:
        end = text.rfind(" ", at, at + width // 2)
    return " ".join(text[start:end].split())


def _media(profile: EditorialProfile, artist: ArtistProfile) -> tuple[float, list[Reason]]:
    reasons: list[Reason] = []
    best = 0.0
    for facet in profile.media:
        via_role = [o for o in artist.occupations if facet.hits(o)]
        if via_role:
            best = max(best, facet.weight)
            reasons.append(
                (f"works in {facet.label} (role: {via_role[0]})", f"lavora con {facet.label_it} (ruolo: {via_role[0]})")
            )
        elif artist.description and facet.hits(artist.description):
            best = max(best, 0.6 * facet.weight)
            reasons.append((f"described as working in {facet.label}", f"descritta/o come attiva/o in {facet.label_it}"))
    return best, reasons


_PLACE_FIELDS_IT = {"citizenship": "cittadinanza", "nationality": "nazionalità", "born in": "nata/o a"}


def _place(profile: EditorialProfile, artist: ArtistProfile) -> tuple[float, list[Reason]]:
    fields = [
        ("citizenship", artist.countries),
        ("nationality", artist.nationalities),
        ("born in", [artist.birth_place] if artist.birth_place else []),
    ]
    best, reason = 0.0, None
    for facet in profile.places:
        if facet.weight <= best:
            continue
        for label, values in fields:
            hit = next((v for v in values if facet.hits(v)), None)
            if hit:
                best = facet.weight
                reason = (f"{label}: {hit} ({facet.label})", f"{_PLACE_FIELDS_IT[label]}: {hit} ({facet.label_it})")
                break
        else:
            if artist.description and facet.hits(artist.description):
                best = 0.6 * facet.weight
                reason = (f"description mentions {facet.label}", f"la descrizione cita {facet.label_it}")
    return best, [reason] if reason else []


def _generation(profile: EditorialProfile, artist: ArtistProfile) -> tuple[float, list[Reason]]:
    year = artist.birth_year
    if year is None or (profile.born_from is None and profile.born_to is None):
        return 0.0, []
    low = profile.born_from if profile.born_from is not None else -10_000
    high = profile.born_to if profile.born_to is not None else 10_000
    if low <= year <= high:
        return 1.0, [
            (f"born {year}, within the profile's generation", f"nata/o nel {year}, rientra nella fascia d'età")
        ]
    distance = low - year if year < low else year - high
    value = max(0.0, 1.0 - distance / max(1, profile.soft_years))
    if value <= 0:
        return 0.0, []
    return value, [
        (
            f"born {year}, {distance} year(s) outside the profile's generation",
            f"nata/o nel {year}, {distance} anni fuori dalla fascia d'età",
        )
    ]


def _network(profile: EditorialProfile, artist: ArtistProfile) -> tuple[float, list[Reason]]:
    for rel in artist.relations:
        if any(k in rel.target_label.lower() for k in profile.network_keywords):
            kind_it = KIND_IT.get(rel.kind, rel.kind.replace("_", " "))
            return 1.0, [(f"{rel.kind.replace('_', ' ')}: {rel.target_label}", f"{kind_it}: {rel.target_label}")]
    gallery = next((r for r in artist.relations if r.kind == "represented_by"), None)
    if gallery is not None:
        return 0.5, [(f"represented by {gallery.target_label}", f"rappresentata/o da {gallery.target_label}")]
    return 0.0, []


def _theme(
    profile: EditorialProfile, artist: ArtistProfile, evidence: ThemeEvidence | None
) -> tuple[float, list[Reason]]:
    evidence = evidence or ThemeEvidence()
    reasons: list[Reason] = []
    value = 0.0
    short = [artist.description, *artist.occupations, *(r.target_label for r in artist.relations)]
    for keyword in profile.theme_keywords:
        hit = next((t for t in short if t and keyword_at(t, keyword) >= 0), None)
        if hit:
            value = 0.7
            reasons.append((f"theme '{keyword}' in: {hit[:100]}", f"tema «{keyword}» in: {hit[:100]}"))
            break
        at = keyword_at(evidence.text, keyword) if evidence.text else -1
        if at >= 0:
            value = 0.6  # a keyword alone can be a false friend ("media landscape"): embeddings add the rest
            quote = _sentence_with(evidence.text, at)
            src = f" ({evidence.source})" if evidence.source else ""
            reasons.append((f"theme '{keyword}'{src}: “{quote}”", f"tema «{keyword}»{src}: «{quote}»"))
            break
    no_long_text = not evidence.source.startswith("Wikipedia") and (evidence.similarity or 0) <= 0
    if not reasons and no_long_text and profile.theme_keywords and (evidence.text or evidence.source):
        # nothing long enough to judge the theme: neutral, and said so
        return 0.2, [
            ("theme not assessable: no long text about the work", "tema non valutabile: nessun testo esteso sul lavoro")
        ]
    if evidence.similarity is not None and evidence.similarity > 0:
        value = max(value, evidence.similarity)
        quote = f": “{evidence.snippet[:200]}”" if evidence.snippet else ""
        quote_it = f": «{evidence.snippet[:200]}»" if evidence.snippet else ""
        reasons.append(
            (
                f"text close to the brief's theme (similarity {evidence.similarity:.2f}){quote}",
                f"testo vicino al tema del bando (affinità {evidence.similarity:.2f}){quote_it}".replace(".", ",", 1),
            )
        )
    return value, reasons


def score_affinity(
    profile: EditorialProfile,
    artist: ArtistProfile,
    *,
    use_network: bool = True,
    theme: ThemeEvidence | None = None,
) -> AffinityResult:
    """``theme`` carries long text and an embedding similarity (optional) for the ``theme`` component."""
    if profile.exclude_deceased and artist.death_year is not None:
        return AffinityResult(
            0.0,
            dict.fromkeys(COMPONENTS, 0.0),
            (f"excluded: died {artist.death_year}",),
            (f"esclusa/o: morta/o nel {artist.death_year}",),
        )
    parts = {
        "media": _media(profile, artist),
        "place": _place(profile, artist),
        "generation": _generation(profile, artist),
        "network": _network(profile, artist) if use_network else (0.0, []),
        "theme": _theme(profile, artist, theme),
    }
    weights = {k: v for k, v in profile.weights.items() if use_network or k != "network"}
    total = sum(weights.values()) or 1.0
    score = sum(weights.get(k, 0.0) * parts[k][0] for k in COMPONENTS) / total
    pairs = [r for k in COMPONENTS for r in parts[k][1]] or [("no criterion met", "nessun criterio soddisfatto")]
    return AffinityResult(
        round(score, 4),
        {k: round(parts[k][0], 4) for k in COMPONENTS},
        tuple(en for en, _ in pairs),
        tuple(it for _, it in pairs),
    )


def popularity_scores(artists: Sequence[ArtistProfile]) -> dict[str, float]:
    """Baseline: log-scaled Wikidata sitelinks (how many Wikipedias cover the artist)."""
    top = max((a.popularity for a in artists), default=0)
    scale = math.log1p(top) or 1.0
    return {a.id: math.log1p(a.popularity) / scale for a in artists}
