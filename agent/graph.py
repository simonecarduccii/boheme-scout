"""Relationship graph between artists found in one session."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .cards import ArtistCard, name_key


def build_graph(cards: Iterable[ArtistCard]) -> dict[str, Any]:
    """Nodes are found artists; edges are visible collaborations (undirected) and follows (directed).

    Relationships pointing to people outside the found set are dropped: the
    graph only describes connections *among* the scouted artists.
    """
    cards = list(cards)
    known = {name_key(c.name): c.name for c in cards}
    nodes = [{"id": c.name, "medium": c.medium, "area": c.area} for c in sorted(cards, key=lambda c: name_key(c.name))]
    edges: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for card in cards:
        for kind, targets in (("collaboration", card.collaborations), ("follows", card.follows)):
            for target in targets:
                other = known.get(name_key(target))
                if other is None or other == card.name:
                    continue
                source, target_name = card.name, other
                if kind == "collaboration" and target_name < source:  # undirected: one canonical order
                    source, target_name = target_name, source
                if (kind, source, target_name) in seen:
                    continue
                seen.add((kind, source, target_name))
                edges.append({"source": source, "target": target_name, "type": kind})
    return {"nodes": nodes, "edges": edges}
