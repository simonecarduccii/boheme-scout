"""Wikidata SPARQL rows and ULAN Linked Art JSON -> ArtistRecord (fictional payloads)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent.opendata import ulan, wikidata
from agent.opendata.fetch import fetch_all, ulan_ids_to_fetch
from agent.opendata.http import Response
from agent.opendata.paths import DataPaths
from agent.opendata.records import ArtistRecord, Relation, load_jsonl, save_jsonl

WD = "http://www.wikidata.org/entity/"


def lit(value: str) -> dict[str, str]:
    return {"type": "literal", "value": value}


def uri(value: str) -> dict[str, str]:
    return {"type": "uri", "value": WD + value}


def sparql(rows: list[dict[str, dict[str, str]]]) -> dict[str, Any]:
    return {"head": {"vars": []}, "results": {"bindings": rows}}


BASE = sparql(
    [
        {
            "item": uri("Q1"),
            "label": lit("Ada Rossi"),
            "description": lit("Italian photographer"),
            "born": lit("1984-03-01T00:00:00Z"),
            "sitelinks": lit("3"),
            "ulan": lit("500000001"),
            "website": lit("https://ada.example"),
        },
        {
            "item": uri("Q2"),
            "label": lit("Ancient One"),
            "born": lit("-0500-01-01T00:00:00Z"),
            "died": lit("-0450-01-01"),
        },
        {"item": uri("Q3")},  # no label: skipped
    ]
)
VALUES = {
    "aliases": sparql(
        [{"item": uri("Q1"), "valueLabel": lit("A. Rossi")}, {"item": uri("Q1"), "valueLabel": lit("Ada Rossi")}]
    ),
    "occupations": sparql([{"item": uri("Q1"), "value": uri("Q33231"), "valueLabel": lit("photographer")}]),
    "countries": sparql(
        [{"item": uri("Q1"), "value": uri("Q38"), "valueLabel": lit("Italy"), "demonym": lit("Italian")}]
    ),
    "birth_place": sparql([{"item": uri("Q1"), "value": uri("Q495"), "valueLabel": lit("Turin")}]),
    "movement": sparql([]),
    "represented_by": sparql([{"item": uri("Q1"), "value": uri("Q77"), "valueLabel": lit("Galleria Esempio")}] * 2),
    "exhibited_at": sparql([{"item": uri("Q404"), "value": uri("Q1"), "valueLabel": lit("orphan row")}]),
    "member_of": sparql([]),
    "student_of": sparql([]),
}


class FakeSparqlClient:
    def __init__(self, status: int = 200) -> None:
        self.queries: list[str] = []
        self.status = status

    def post_form(self, url: str, form: dict[str, str], *, accept: str = "") -> Response:
        query = form["query"]
        self.queries.append(query)
        if "GROUP BY ?item" in query:
            payload = BASE
        else:
            payload = next(
                VALUES[k] for k, t in wikidata.VALUE_QUERIES.items() if wikidata.build_query(t, 1960) == query
            )
        return Response(self.status, json.dumps(payload).encode(), {})


def test_wikidata_rows_become_records() -> None:
    client = FakeSparqlClient()
    records = wikidata.fetch_artists(client, min_year=1960)  # type: ignore[arg-type]
    assert [r.source_id for r in records] == ["Q1", "Q2"]
    ada = records[0]
    assert ada.name == "Ada Rossi" and ada.birth_year == 1984 and ada.popularity == 3
    assert ada.aliases == ["A. Rossi"]
    assert ada.countries == ["Italy"] and ada.nationalities == ["Italian"] and ada.birth_place == "Turin"
    assert ada.external_ids == {"ulan": "500000001"}
    assert ada.relations == [Relation("represented_by", "wikidata:Q77", "Galleria Esempio")]
    assert ada.url == "https://www.wikidata.org/wiki/Q1"
    assert records[1].birth_year == -500 and records[1].death_year == -450
    assert all("FILTER(YEAR(?birth) >= 1960)" in q for q in client.queries)
    assert len(client.queries) == 1 + len(wikidata.VALUE_QUERIES)


def test_wikidata_endpoint_error_is_raised() -> None:
    with pytest.raises(RuntimeError, match="503"):
        wikidata.run_query(FakeSparqlClient(status=503), "SELECT ?item {} GROUP BY ?item")  # type: ignore[arg-type]


def linked_art(ulan_id: str = "500000001") -> dict[str, Any]:
    return {
        "id": f"https://data.getty.edu/vocab/ulan/{ulan_id}",
        "_label": "Rossi, Ada",
        "type": "Person",
        "identified_by": [
            {"type": "Identifier", "content": int(ulan_id)},
            {"type": "Name", "content": "Rossi, Ada"},
            {"type": "Name", "content": "Rossi, Ada Maria"},
        ],
        "born": {
            "timespan": {"begin_of_the_begin": "1984-01-01T00:00:00"},
            "took_place_at": [{"_label": "Torino"}],
        },
        "died": {"timespan": {"end_of_the_end": "2083-12-31T23:59:59"}},
        "classified_as": [
            {"_label": "Italian (modern)", "classified_as": [{"id": "http://vocab.getty.edu/aat/300379842"}]},
            {"_label": "photographers", "classified_as": [{"id": "http://vocab.getty.edu/aat/300435108"}]},
            {"_label": "female", "classified_as": [{"id": "http://vocab.getty.edu/aat/300055147"}]},
        ],
        "attributed_by": [
            {
                "assigned_property": "gvp:ulan1303_collaborated_with",
                "assigned": [{"id": "x/ulan/500000002", "_label": "Bianchi, Luca"}],
            },
            {
                "assigned_property": "gvp:ulan1511_child_of",
                "assigned": [{"id": "x/ulan/500000009", "_label": "Rossi, Parent"}],
            },
            {
                "assigned_property": "gvp:ulan2572_founder_of",
                "assigned": [{"id": "x/ulan/500000010", "_label": "Studio X"}],
            },
            {"assigned_property": "other", "assigned": []},
        ],
        "referred_to_by": [
            {
                "classified_as": [{"id": "http://vocab.getty.edu/aat/300435416"}],
                "content": "Photographer working in Turin.",
            }
        ],
    }


def test_ulan_record_keeps_professional_facts_only() -> None:
    record = ulan.parse_record(linked_art())
    assert record.name == "Ada Rossi" and record.source_id == "500000001"
    assert record.aliases == ["Ada Maria Rossi"]
    assert record.birth_year == 1984 and record.death_year is None  # far-future placeholder dropped
    assert record.birth_place == "Torino" and record.nationalities == ["Italian"]
    assert record.occupations == ["photographers"]
    kinds = {(r.kind, r.target_id) for r in record.relations}
    assert kinds == {("collaborated_with", "ulan:500000002"), ("member_of", "ulan:500000010")}  # family dropped
    assert "female" not in json.dumps(record.to_dict())
    assert record.description == "Photographer working in Turin."


class FakeGetClient:
    def __init__(self) -> None:
        self.requests_sent = 0
        self.cache_hits = 0

    def get(self, url: str, *, accept: str = "") -> Response:
        self.requests_sent += 1
        ulan_id = url.rsplit("/", 1)[-1].removesuffix(".json")
        if ulan_id.endswith("404"):
            return Response(404, b"", {})
        return Response(200, json.dumps(linked_art(ulan_id)).encode(), {})


def test_fetch_records_logs_failures() -> None:
    logs: list[str] = []
    ids = [str(500000000 + i) for i in range(100)] + ["500000404"]
    records = ulan.fetch_records(FakeGetClient(), ids, log=logs.append)  # type: ignore[arg-type]
    assert len(records) == 100
    assert any("HTTP 404" in m for m in logs) and any("100/101" in m for m in logs)


def test_jsonl_round_trip_and_sampling(tmp_path: Path) -> None:
    records = [
        ArtistRecord("wikidata", f"Q{i}", f"A{i}", external_ids={"ulan": str(i)} if i % 2 else {}) for i in range(10)
    ]
    path = tmp_path / "x.jsonl"
    assert save_jsonl(records, path) == 10
    assert load_jsonl(path) == records
    ids = ulan_ids_to_fetch(records, 3)
    assert len(ids) == 3 and set(ids) <= {"1", "3", "5", "7", "9"}
    assert ulan_ids_to_fetch(records, 4)[:3] == ids  # the sample grows monotonically


def test_fetch_all_writes_both_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = DataPaths(tmp_path)
    fake = [ArtistRecord("wikidata", "Q1", "Ada Rossi", external_ids={"ulan": "500000001"})]
    monkeypatch.setattr(wikidata, "fetch_artists", lambda client, min_year, log: fake)
    counts = fetch_all(paths, FakeGetClient(), log=lambda _m: None)  # type: ignore[arg-type]
    assert counts == (1, 1)
    assert load_jsonl(paths.ulan)[0].name == "Ada Rossi"
    # second run reuses the Wikidata file instead of downloading it again
    monkeypatch.setattr(wikidata, "fetch_artists", lambda *a, **k: pytest.fail("should not re-download"))
    assert fetch_all(paths, FakeGetClient(), log=lambda _m: None) == (1, 1)  # type: ignore[arg-type]
