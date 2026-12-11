"""Enrichment: fold matched source records into one profile per artist."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .matching import Match
from .records import ArtistRecord, Relation


@dataclass
class ArtistProfile:
    """One artist across sources. ``id`` is the Wikidata key when there is one."""

    id: str
    name: str
    records: list[ArtistRecord]
    match_score: float | None = None
    match_reasons: tuple[str, ...] = ()
    conflicts: list[str] = field(default_factory=list)

    def _union(self, attr: str) -> list[str]:
        out: dict[str, None] = {}
        for record in self.records:
            for value in getattr(record, attr):
                out.setdefault(value, None)
        return list(out)

    @property
    def aliases(self) -> list[str]:
        return [a for a in self._union("aliases") if a != self.name]

    @property
    def occupations(self) -> list[str]:
        return self._union("occupations")

    @property
    def nationalities(self) -> list[str]:
        return self._union("nationalities")

    @property
    def countries(self) -> list[str]:
        return self._union("countries")

    @property
    def relations(self) -> list[Relation]:
        seen: dict[tuple[str, str], Relation] = {}
        for record in self.records:
            for rel in record.relations:
                seen.setdefault((rel.kind, rel.target_id), rel)
        return list(seen.values())

    def _first(self, attr: str) -> Any:
        for record in self.records:
            value = getattr(record, attr)
            if value not in (None, "", 0):
                return value
        return None

    @property
    def birth_year(self) -> int | None:
        value: int | None = self._first("birth_year")
        return value

    @property
    def death_year(self) -> int | None:
        value: int | None = self._first("death_year")
        return value

    @property
    def birth_place(self) -> str:
        return str(self._first("birth_place") or "")

    @property
    def description(self) -> str:
        return str(self._first("description") or "")

    @property
    def popularity(self) -> int:
        return max((r.popularity for r in self.records), default=0)

    @property
    def website(self) -> str:
        return str(self._first("website") or "")

    @property
    def sources(self) -> list[dict[str, str]]:
        return [{"source": r.source, "id": r.source_id, "url": r.url} for r in self.records]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "aliases": self.aliases,
            "description": self.description,
            "birth_year": self.birth_year,
            "death_year": self.death_year,
            "birth_place": self.birth_place,
            "nationalities": self.nationalities,
            "countries": self.countries,
            "occupations": self.occupations,
            "relations": [
                {"kind": r.kind, "target_id": r.target_id, "target_label": r.target_label} for r in self.relations
            ],
            "popularity": self.popularity,
            "website": self.website,
            "sources": self.sources,
            "match_score": self.match_score,
            "match_reasons": list(self.match_reasons),
            "conflicts": self.conflicts,
        }


def _conflicts(records: Sequence[ArtistRecord]) -> list[str]:
    out: list[str] = []
    for attr in ("birth_year", "death_year"):
        values = {getattr(r, attr) for r in records if getattr(r, attr) is not None}
        if len(values) > 1:
            out.append(f"{attr}: " + " vs ".join(str(v) for v in sorted(values)))
    return out


def merge_records(
    primary: Iterable[ArtistRecord], secondary: Iterable[ArtistRecord], matches: Iterable[Match]
) -> list[ArtistProfile]:
    """One profile per primary record (enriched with its match), plus unmatched secondary records."""
    secondary_by_key = {r.key: r for r in secondary}
    match_by_left = {m.left: m for m in matches}
    used: set[str] = set()
    profiles: list[ArtistProfile] = []
    for record in primary:
        match = match_by_left.get(record.key)
        other = secondary_by_key.get(match.right) if match else None
        if match is not None and other is not None:
            used.add(other.key)
            records = [record, other]
            profiles.append(
                ArtistProfile(record.key, record.name, records, match.score, match.reasons, _conflicts(records))
            )
        else:
            profiles.append(ArtistProfile(record.key, record.name, [record]))
    for key, record in secondary_by_key.items():
        if key not in used:
            profiles.append(ArtistProfile(key, record.name, [record]))
    return profiles
