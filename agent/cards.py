"""Artist cards and the de-duplicating collection that merges them across pages."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlparse

from .query import ScoutQuery

EXPORT_FIELDS = (
    "name",
    "links",
    "medium",
    "themes",
    "area",
    "public_contacts",
    "collaborations",
    "match_reason",
    "score",
)
_LIST_FIELDS = ("links", "medium", "themes", "public_contacts", "collaborations", "follows", "handles")


def name_key(name: str) -> str:
    """Normalize a person's name for de-duplication ("Àda  Rossi" == "ada rossi")."""
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(folded.lower().split())


def _merge_unique(left: list[str], right: Iterable[str]) -> list[str]:
    out = list(left)
    out += [item for item in right if item and item not in out]
    return out


@dataclass
class ArtistCard:
    """Everything publicly visible about one artist.

    ``follows``, ``handles`` and ``primary`` are internal: the first two feed the
    relationship graph and handle resolution; ``primary`` marks a card read from
    the artist's own page (portfolio or profile), whose area is trusted over a
    mention elsewhere. None of them is part of the exported card.
    """

    name: str
    links: list[str] = field(default_factory=list)
    medium: list[str] = field(default_factory=list)
    themes: list[str] = field(default_factory=list)
    area: str = ""
    public_contacts: list[str] = field(default_factory=list)
    collaborations: list[str] = field(default_factory=list)
    follows: list[str] = field(default_factory=list)
    handles: list[str] = field(default_factory=list)
    match_reason: str = ""
    score: float = 0.0
    primary: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ArtistCard | None:
        """Build a card from loosely structured (e.g. LLM) output; None if unusable."""
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        values: dict[str, Any] = {"name": " ".join(name.split())}
        for key in _LIST_FIELDS:
            value = raw.get(key, [])
            if isinstance(value, str):
                value = [value]
            values[key] = [str(v).strip() for v in value if isinstance(v, (str, int)) and str(v).strip()]
        values["area"] = str(raw.get("area") or "").strip()
        return cls(**values)

    def merge(self, other: ArtistCard) -> None:
        """Fold ``other`` (same artist, seen on another page) into this card."""
        for key in _LIST_FIELDS:
            setattr(self, key, _merge_unique(getattr(self, key), getattr(other, key)))
        if other.primary and not self.primary and other.area:
            # The artist's own page beats a listing or an exhibition page that mentions them.
            self.area = other.area
        else:
            self.area = self.area or other.area
        self.primary = self.primary or other.primary

    def to_record(self) -> dict[str, Any]:
        """The exported card: exactly the public fields, in a stable order."""
        data = asdict(self)
        return {key: data[key] for key in EXPORT_FIELDS}


class CardBook:
    """Collects cards from every visited page and merges duplicates."""

    def __init__(self) -> None:
        self._cards: dict[str, ArtistCard] = {}

    def __len__(self) -> int:
        return len(self._cards)

    def add(self, cards: Iterable[ArtistCard]) -> None:
        for card in cards:
            key = name_key(card.name)
            if key in self._cards:
                self._cards[key].merge(card)
            else:
                self._cards[key] = card
        self._resolve_handles()

    def all(self) -> list[ArtistCard]:
        return list(self._cards.values())

    def ranked(self, query: ScoutQuery) -> list[ArtistCard]:
        """Score every card and return the matches, best first."""
        matches = []
        for card in self._cards.values():
            result = query.score(card)
            card.score, card.match_reason = result.value, result.reason
            if result.is_match:
                matches.append(card)
        return sorted(matches, key=lambda c: (-c.score, name_key(c.name)))

    def _resolve_handles(self) -> None:
        """Replace "@handle" references with artist names once the handle is known.

        Handles come from profile titles and from profile links on the card
        (e.g. a portfolio's ``sameAs`` pointing to ``.../luca.bianchi.archive/``).
        """
        by_handle: dict[str, str] = {}
        for card in self._cards.values():
            segments = [urlparse(link).path.strip("/").split("/")[0] for link in card.links]
            for handle in card.handles + ["@" + seg for seg in segments if seg]:
                by_handle.setdefault(handle.lower(), card.name)
        for card in self._cards.values():
            for key in ("collaborations", "follows"):
                resolved = [by_handle.get(v.lower(), v) for v in getattr(card, key)]
                resolved = [v for v in resolved if name_key(v) != name_key(card.name)]
                setattr(card, key, _merge_unique([], resolved))
