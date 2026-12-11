"""A source-neutral artist record, and JSONL storage for lists of them."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SOURCE_URLS = {
    "wikidata": "https://www.wikidata.org/wiki/{id}",
    "ulan": "http://vocab.getty.edu/page/ulan/{id}",
}


@dataclass
class Relation:
    """A link from an artist to another entity (gallery, exhibition, movement, group or person)."""

    kind: str  # represented_by | exhibited_at | movement | member_of | collaborated_with | ...
    target_id: str  # source-qualified id, e.g. "wikidata:Q123" or "ulan:500..."
    target_label: str


@dataclass
class ArtistRecord:
    """One artist as described by one source. Only public, professional facts are kept."""

    source: str  # "wikidata" | "ulan"
    source_id: str  # QID or ULAN id
    name: str
    aliases: list[str] = field(default_factory=list)
    description: str = ""
    birth_year: int | None = None
    death_year: int | None = None
    birth_place: str = ""
    nationalities: list[str] = field(default_factory=list)  # demonyms / nationality labels
    countries: list[str] = field(default_factory=list)  # country-of-citizenship labels
    occupations: list[str] = field(default_factory=list)
    external_ids: dict[str, str] = field(default_factory=dict)  # e.g. {"ulan": "500..."}
    relations: list[Relation] = field(default_factory=list)
    popularity: int = 0  # Wikidata sitelinks; 0 when unknown
    website: str = ""

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_id}"

    @property
    def url(self) -> str:
        template = SOURCE_URLS.get(self.source, "")
        return template.format(id=self.source_id) if template else ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArtistRecord:
        payload = dict(data)
        payload["relations"] = [Relation(**r) for r in payload.get("relations", [])]
        return cls(**payload)


def save_jsonl(records: Iterable[ArtistRecord], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
            count += 1
    return count


def load_jsonl(path: Path) -> list[ArtistRecord]:
    with path.open(encoding="utf-8") as handle:
        return [ArtistRecord.from_dict(json.loads(line)) for line in handle if line.strip()]
