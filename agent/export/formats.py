"""JSON / CSV exports and the per-run output folder."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..cards import EXPORT_FIELDS, ArtistCard
from .notion import to_notion_pages

if TYPE_CHECKING:
    from ..loop import ScoutResult


def _dump(data: Any, path: Path) -> Path:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def write_json(cards: Iterable[ArtistCard], path: str | Path) -> Path:
    return _dump([c.to_record() for c in cards], Path(path))


def write_csv(cards: Iterable[ArtistCard], path: str | Path) -> Path:
    """One row per artist; list fields are joined with "; "."""
    path = Path(path)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPORT_FIELDS)
        writer.writeheader()
        for card in cards:
            record = card.to_record()
            writer.writerow({k: "; ".join(v) if isinstance(v, list) else v for k, v in record.items()})
    return path


def write_graph(graph: dict[str, Any], path: str | Path) -> Path:
    return _dump(graph, Path(path))


def save_run(result: ScoutResult, root: str | Path = "runs") -> Path:
    """Write trace, cards (JSON + CSV), graph and Notion rows to ``root/<timestamp>-<goal>/``."""
    slug = re.sub(r"[^a-z0-9]+", "-", result.goal.lower()).strip("-")[:40]
    folder = Path(root) / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}"
    folder.mkdir(parents=True, exist_ok=True)
    _dump({**result.summary(), "trace": result.trace}, folder / "trace.json")
    write_json(result.cards, folder / "artists.json")
    write_csv(result.cards, folder / "artists.csv")
    write_graph(result.graph, folder / "graph.json")
    _dump(to_notion_pages(result.cards), folder / "notion_rows.json")
    return folder
