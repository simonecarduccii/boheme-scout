"""Default locations. Everything under ``data/`` is git-ignored and re-creatable."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DataPaths:
    root: Path = Path("data")

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def wikidata(self) -> Path:
        return self.root / "raw" / "wikidata_artists.jsonl"

    @property
    def ulan(self) -> Path:
        return self.root / "raw" / "ulan_records.jsonl"

    @property
    def distractors(self) -> Path:
        return self.root / "raw" / "ulan_distractors.jsonl"

    @property
    def matches(self) -> Path:
        return self.root / "derived" / "matches.json"

    @property
    def merged(self) -> Path:
        return self.root / "derived" / "artists_merged.jsonl"

    @property
    def model(self) -> Path:
        return self.root / "derived" / "matcher_model.json"

    @property
    def embeddings(self) -> Path:
        return self.root / "derived" / "embeddings"

    @property
    def out(self) -> Path:
        return self.root / "out"
