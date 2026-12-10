"""Parse a scouting goal into explicit criteria and score artist cards against it."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .cards import ArtistCard

# Canonical value -> surface forms (English and Italian), matched on word starts.
MEDIUMS: dict[str, tuple[str, ...]] = {
    "photography": ("photograph", "photo ", "fotograf"),
    "painting": ("painter", "painting", "pittur", "pittric"),
    "sculpture": ("sculpt", "scultur", "scultric"),
    "illustration": ("illustrat", "drawing", "draws"),
    "video": ("video", "moving image", "film"),
    "installation": ("installation", "installazion"),
    "performance": ("performance",),
    "textile": ("textile", "tessil", "weaving"),
}
AREAS: dict[str, tuple[str, ...]] = {
    "Turin": ("turin", "torino"),
    "Milan": ("milan", "milano"),
    "Rome": ("rome", "roma"),
    "Bologna": ("bologna",),
    "Naples": ("naples", "napoli"),
    "Palermo": ("palermo",),
    "Florence": ("florence", "firenze"),
    "Venice": ("venice", "venezia"),
    "Genoa": ("genoa", "genova"),
}
THEMES: dict[str, tuple[str, ...]] = {
    "urban memory": ("urban memory", "memoria urbana"),
    "public space": ("public space", "spazio pubblico"),
    "archives": ("archive", "archivi"),
    "migration": ("migration", "migrazion"),
    "landscape": ("landscape", "paesaggi"),
    "identity": ("identity", "identità"),
    "the body": ("the body", "corpo"),
    "ecology": ("ecolog", "climate"),
    "labour": ("labour", "labor", "factory", "factories", "lavoro"),
    "materials": ("material", "materia"),
}
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "a few": 3, "some": 3}
_BASED_IN = re.compile(r"(?:based in|lives and works in|living in|from)\s+([A-Z][a-zà-ü]+)")


def _find(vocab: dict[str, tuple[str, ...]], text: str) -> list[str]:
    """Return canonical vocabulary entries mentioned in ``text``, in order of first mention."""
    lowered = " " + text.lower() + " "
    hits: list[tuple[int, str]] = []
    for canonical, forms in vocab.items():
        positions = [m.start() for form in forms for m in re.finditer(r"(?<![a-z])" + re.escape(form), lowered)]
        if positions:
            hits.append((min(positions), canonical))
    return [name for _, name in sorted(hits)]


def find_mediums(text: str) -> list[str]:
    return _find(MEDIUMS, text)


def find_themes(text: str) -> list[str]:
    return _find(THEMES, text)


def find_area(text: str) -> str:
    """Best guess of where an artist is based: an explicit "based in X" wins over the first city mentioned."""
    for match in _BASED_IN.finditer(text):
        areas = _find(AREAS, match.group(1))
        if areas:
            return areas[0]
    areas = _find(AREAS, text)
    return areas[0] if areas else ""


@dataclass(frozen=True)
class Score:
    value: float
    reason: str
    is_match: bool


@dataclass(frozen=True)
class ScoutQuery:
    """Explicit, checkable criteria extracted from the natural-language goal."""

    goal: str
    mediums: frozenset[str] = field(default_factory=frozenset)
    areas: frozenset[str] = field(default_factory=frozenset)
    themes: frozenset[str] = field(default_factory=frozenset)
    min_matches: int = 3

    @classmethod
    def parse(cls, goal: str, default_count: int = 3) -> ScoutQuery:
        lowered = goal.lower()
        count = next((n for word, n in _NUMBERS.items() if re.search(rf"\b{word}\b", lowered)), None)
        digits = re.search(r"\b(\d{1,2})\b", lowered)
        if digits:
            count = int(digits.group(1))
        return cls(
            goal=goal,
            mediums=frozenset(find_mediums(goal)),
            areas=frozenset(_find(AREAS, goal)),
            themes=frozenset(find_themes(goal)),
            min_matches=count or default_count,
        )

    @property
    def keywords(self) -> set[str]:
        """Lower-case terms useful for ranking links."""
        terms = {form.strip() for m in self.mediums for form in MEDIUMS[m]}
        terms |= {form for a in self.areas for form in AREAS[a]}
        terms |= {form for t in self.themes for form in THEMES[t]}
        return terms

    def score(self, card: ArtistCard) -> Score:
        """Score in [0, 1]. Each criterion named in the goal must be met at least partially."""
        reasons, parts, hard_ok = [], [], True
        if self.mediums:
            hit = self.mediums & set(card.medium)
            parts.append(1.0 if hit else 0.0)
            hard_ok &= bool(hit)
            if hit:
                reasons.append("works in " + ", ".join(sorted(hit)))
        if self.areas:
            hit = card.area in self.areas
            parts.append(1.0 if hit else 0.0)
            hard_ok &= hit
            if hit:
                reasons.append(f"based in {card.area}")
        if self.themes:
            hit = self.themes & set(card.themes)
            parts.append(len(hit) / len(self.themes))
            hard_ok &= bool(hit)
            if hit:
                reasons.append("themes: " + ", ".join(sorted(hit)))
        value = sum(parts) / len(parts) if parts else 0.0
        if card.collaborations:
            reasons.append(f"{len(card.collaborations)} visible collaboration(s)")
        return Score(round(value, 2), "; ".join(reasons), hard_ok and bool(parts))
