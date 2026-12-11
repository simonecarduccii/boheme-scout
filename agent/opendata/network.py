"""Artist - gallery - exhibition - movement - group graph (networkx) and its exports."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from itertools import combinations
from pathlib import Path
from typing import Any

import networkx as nx

from .merge import ArtistProfile

# relation kind -> node type of its target
TARGET_TYPES = {
    "represented_by": "gallery",
    "exhibited_at": "exhibition",
    "movement": "movement",
    "member_of": "group",
    "student_of": "person",
    "teacher_of": "person",
    "collaborated_with": "person",
    "influenced": "person",
}
PERSON_KINDS = {"student_of", "teacher_of", "collaborated_with", "influenced"}


def build_network(
    profiles: Iterable[ArtistProfile], *, co_exhibition_edges: bool = True, keep_isolated: bool = False
) -> nx.MultiGraph:
    """Nodes: artists (``type=artist``) and the entities they relate to. Edges carry ``kind``.

    Relations that point at another known artist (through any of its source ids)
    become artist-artist edges. Artists sharing an exhibition get a derived
    ``co_exhibited`` edge, the visible trace of a collaboration. Artists with no
    relation at all are dropped unless ``keep_isolated`` (they make exports huge
    and carry no network information).
    """
    profiles = list(profiles)
    graph = nx.MultiGraph()
    alias_to_artist: dict[str, str] = {}
    for profile in profiles:
        graph.add_node(profile.id, type="artist", label=profile.name, popularity=profile.popularity)
        for source in profile.sources:
            alias_to_artist[f"{source['source']}:{source['id']}"] = profile.id
    exhibitions: dict[str, set[str]] = defaultdict(set)
    for profile in profiles:
        for rel in profile.relations:
            target = alias_to_artist.get(rel.target_id, rel.target_id)
            if target == profile.id:
                continue
            if target not in graph:
                graph.add_node(target, type=TARGET_TYPES.get(rel.kind, "other"), label=rel.target_label)
            if graph.has_edge(profile.id, target, key=rel.kind):
                continue
            graph.add_edge(profile.id, target, key=rel.kind, kind=rel.kind)
            if rel.kind == "exhibited_at":
                exhibitions[target].add(profile.id)
    if co_exhibition_edges:
        for exhibition, artists in exhibitions.items():
            for a, b in combinations(sorted(artists), 2):
                if not graph.has_edge(a, b, key="co_exhibited"):
                    graph.add_edge(a, b, key="co_exhibited", kind="co_exhibited", via=exhibition)
    if not keep_isolated:
        graph.remove_nodes_from([n for n in list(graph.nodes) if graph.degree(n) == 0])
    return graph


def summary(graph: nx.MultiGraph) -> dict[str, Any]:
    node_types: dict[str, int] = defaultdict(int)
    for _, data in graph.nodes(data=True):
        node_types[data.get("type", "other")] += 1
    edge_kinds: dict[str, int] = defaultdict(int)
    for _, _, data in graph.edges(data=True):
        edge_kinds[data.get("kind", "other")] += 1
    artists = [n for n, d in graph.nodes(data=True) if d.get("type") == "artist"]
    connected = sum(1 for n in artists if graph.degree(n) > 0)
    return {
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "node_types": dict(sorted(node_types.items())),
        "edge_kinds": dict(sorted(edge_kinds.items())),
        "artists_with_edges": connected,
    }


def export_network(graph: nx.MultiGraph, out_dir: Path) -> dict[str, Path]:
    """Write ``graph.graphml`` (Gephi, Cytoscape) and ``graph.json`` (node-link, for web UIs)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    graphml = out_dir / "graph.graphml"
    nx.write_graphml(graph, graphml)
    payload = {
        "nodes": [{"id": n, **d} for n, d in sorted(graph.nodes(data=True))],
        "edges": [
            {"source": u, "target": v, **d}
            for u, v, d in sorted(graph.edges(data=True), key=lambda e: (e[0], e[1], e[2].get("kind", "")))
        ],
    }
    node_link = out_dir / "graph.json"
    node_link.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"graphml": graphml, "json": node_link}
