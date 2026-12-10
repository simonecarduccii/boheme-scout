"""JSON, CSV, graph and Notion exports."""

from __future__ import annotations

import csv
import json

from agent.cards import EXPORT_FIELDS, ArtistCard
from agent.export.formats import write_csv, write_graph, write_json
from agent.export.notion import to_notion_pages
from agent.graph import build_graph

CARDS = [
    ArtistCard(
        name="Ada Rossi",
        links=["https://w.example/ada"],
        medium=["photography"],
        area="Turin",
        themes=["urban memory"],
        public_contacts=["ada@example.org"],
        collaborations=["Luca Bianchi", "@stranger"],
        follows=["Luca Bianchi"],
        match_reason="works in photography",
        score=1.0,
    ),
    ArtistCard(
        name="Luca Bianchi",
        medium=["photography"],
        area="Turin",
        collaborations=["Ada Rossi"],
        follows=["Ada Rossi", "Nobody Known"],
    ),
]


def test_json_and_csv_have_exactly_the_card_fields(tmp_path):
    records = json.loads(write_json(CARDS, tmp_path / "a.json").read_text())
    assert list(records[0]) == list(EXPORT_FIELDS)
    assert "follows" not in records[0]
    rows = list(csv.DictReader(write_csv(CARDS, tmp_path / "a.csv").open(encoding="utf-8")))
    assert rows[0]["collaborations"] == "Luca Bianchi; @stranger"
    assert rows[0]["score"] == "1.0"


def test_graph_keeps_only_relations_among_found_artists(tmp_path):
    graph = build_graph(CARDS)
    assert [n["id"] for n in graph["nodes"]] == ["Ada Rossi", "Luca Bianchi"]
    assert graph["edges"] == [
        {"source": "Ada Rossi", "target": "Luca Bianchi", "type": "collaboration"},  # de-duplicated
        {"source": "Ada Rossi", "target": "Luca Bianchi", "type": "follows"},
        {"source": "Luca Bianchi", "target": "Ada Rossi", "type": "follows"},
    ]
    assert json.loads(write_graph(graph, tmp_path / "g.json").read_text()) == graph


def test_notion_rows_match_the_database_property_format():
    [page, other] = to_notion_pages(CARDS, database_id="db123")
    assert page["parent"] == {"database_id": "db123"}
    props = page["properties"]
    assert props["Name"] == {"title": [{"text": {"content": "Ada Rossi"}}]}
    assert props["Medium"] == {"multi_select": [{"name": "photography"}]}
    assert props["Area"] == {"select": {"name": "Turin"}}
    assert props["Score"] == {"number": 1.0}
    assert props["Primary link"] == {"url": "https://w.example/ada"}
    assert other["properties"]["Primary link"] == {"url": None}
    assert other["properties"]["Public contacts"] == {"rich_text": []}
