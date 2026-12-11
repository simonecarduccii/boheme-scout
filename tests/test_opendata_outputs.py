"""Merge, graph, affinity, review queue and the CLI, on fictional records."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import networkx as nx
import pytest
from opendata_fixtures import synthetic_dataset

from agent.opendata.affinity import EditorialProfile, popularity_scores, score_affinity
from agent.opendata.cli import main
from agent.opendata.eval_affinity import (
    auc,
    evaluate_cross_source,
    evaluate_references,
    ranking_metrics,
    ulan_meets_profile,
)
from agent.opendata.matching import Match
from agent.opendata.merge import ArtistProfile, merge_records
from agent.opendata.network import build_network, export_network, summary
from agent.opendata.paths import DataPaths
from agent.opendata.records import ArtistRecord, Relation, save_jsonl
from agent.opendata.review import SCHEMA_PATH, build_queue, validate_queue, write_queue

EXAMPLE_PROFILE = Path(__file__).resolve().parents[1] / "profiles" / "example.json"


def profile() -> EditorialProfile:
    return EditorialProfile.load(EXAMPLE_PROFILE)


def wd(qid: str, name: str, **kw: object) -> ArtistRecord:
    return ArtistRecord("wikidata", qid, name, **kw)  # type: ignore[arg-type]


def test_merge_enriches_and_flags_conflicts() -> None:
    w = [wd("Q1", "Ada Rossi", birth_year=1984, countries=["Italy"], popularity=5), wd("Q2", "Solo One")]
    u = [
        ArtistRecord(
            "ulan",
            "1",
            "Ada Rossi",
            aliases=["A. Rossi"],
            birth_year=1985,
            occupations=["photographers"],
            relations=[Relation("collaborated_with", "ulan:2", "Luca Bianchi")],
        ),
        ArtistRecord("ulan", "2", "Luca Bianchi", birth_place="Milano"),
    ]
    profiles = merge_records(w, u, [Match("wikidata:Q1", "ulan:1", 0.97, ("same name",))])
    ada = profiles[0]
    assert [s["source"] for s in ada.sources] == ["wikidata", "ulan"]
    assert ada.occupations == ["photographers"] and ada.aliases == ["A. Rossi"]
    assert ada.conflicts == ["birth_year: 1984 vs 1985"] and ada.birth_year == 1984
    assert ada.popularity == 5 and ada.to_dict()["match_reasons"] == ["same name"]
    assert [p.id for p in profiles] == ["wikidata:Q1", "wikidata:Q2", "ulan:2"]
    assert profiles[2].birth_place == "Milano" and profiles[1].death_year is None and profiles[1].website == ""


def test_network_links_artists_galleries_and_co_exhibitions(tmp_path: Path) -> None:
    show = Relation("exhibited_at", "wikidata:Q900", "Example Biennale 2019")
    profiles = [
        ArtistProfile(
            "wikidata:Q1",
            "Ada",
            [wd("Q1", "Ada", relations=[show, Relation("represented_by", "wikidata:Q77", "Galleria")])],
        ),
        ArtistProfile("wikidata:Q2", "Luca", [wd("Q2", "Luca", relations=[show, show])]),
        ArtistProfile(
            "ulan:3",
            "Marta",
            [
                ArtistRecord(
                    "ulan",
                    "3",
                    "Marta",
                    relations=[
                        Relation("collaborated_with", "wikidata:Q1", "Ada"),
                        Relation("collaborated_with", "ulan:3", "self"),
                    ],
                )
            ],
        ),
    ]
    graph = build_network([*profiles, ArtistProfile("wikidata:Q5", "Alone", [wd("Q5", "Alone")])])
    assert "wikidata:Q5" not in graph
    assert "wikidata:Q5" in build_network(
        [ArtistProfile("wikidata:Q5", "Alone", [wd("Q5", "Alone")])], keep_isolated=True
    )
    assert graph.nodes["wikidata:Q77"]["type"] == "gallery"
    assert graph.has_edge("wikidata:Q1", "wikidata:Q2", key="co_exhibited")
    assert graph.has_edge("ulan:3", "wikidata:Q1", key="collaborated_with")
    stats = summary(graph)
    assert stats["node_types"] == {"artist": 3, "exhibition": 1, "gallery": 1}
    assert stats["edge_kinds"]["exhibited_at"] == 2 and stats["artists_with_edges"] == 3
    files = export_network(graph, tmp_path)
    assert nx.read_graphml(files["graphml"]).number_of_nodes() == 5
    payload = json.loads(files["json"].read_text())
    assert {e["kind"] for e in payload["edges"]} == {
        "exhibited_at",
        "represented_by",
        "co_exhibited",
        "collaborated_with",
    }
    assert build_network(profiles, co_exhibition_edges=False).number_of_edges() == stats["edges"] - 1


def test_affinity_scores_with_readable_reasons() -> None:
    p = profile()
    fit = ArtistProfile(
        "wikidata:Q1",
        "Ada",
        [
            wd(
                "Q1",
                "Ada",
                birth_year=1990,
                countries=["Italy"],
                occupations=["photographer"],
                relations=[Relation("exhibited_at", "wikidata:Q9", "Example Biennale")],
            )
        ],
    )
    result = score_affinity(p, fit)
    assert result.score == pytest.approx(1.0)
    assert result.reasons == (
        "works in photography (role: photographer)",
        "citizenship: Italy (Italy)",
        "born 1990, within the profile's generation",
        "exhibited at: Example Biennale",
    )
    weak = ArtistProfile(
        "wikidata:Q2",
        "Old",
        [
            wd(
                "Q2",
                "Old",
                birth_year=1975,
                description="French video maker",
                birth_place="Lyon",
                relations=[Relation("represented_by", "wikidata:Q8", "Some Gallery")],
            )
        ],
    )
    r2 = score_affinity(p, weak)
    assert 0 < r2.score < 0.6
    assert "described as working in video and moving image" in r2.reasons
    assert "description mentions Europe" in r2.reasons and "represented by Some Gallery" in r2.reasons
    assert any("5 year(s) outside" in r for r in r2.reasons)
    none = score_affinity(p, ArtistProfile("x", "X", [wd("Q3", "X")]))
    assert none.score == 0 and none.reasons == ("no criterion met",)
    dead = score_affinity(p, ArtistProfile("y", "Y", [wd("Q4", "Y", death_year=2001)]))
    assert dead.reasons == ("excluded: died 2001",)
    assert score_affinity(p, fit, use_network=False).components["network"] == 0.0


def test_profile_validation_and_open_generation() -> None:
    with pytest.raises(ValueError, match="unknown weight"):
        EditorialProfile.from_dict({"name": "x", "weights": {"fame": 1}})
    open_ended = EditorialProfile.from_dict({"name": "x", "generation": {"born_from": 1990}})
    assert open_ended.weights["media"] == 0.4
    young = ArtistProfile("a", "A", [wd("Q1", "A", birth_year=2001)])
    assert score_affinity(open_ended, young).components["generation"] == 1.0
    assert score_affinity(EditorialProfile("y"), young).components["generation"] == 0.0


def test_popularity_and_ranking_metrics() -> None:
    artists = [ArtistProfile(f"a{i}", "A", [wd(f"Q{i}", "A", popularity=i)]) for i in range(4)]
    pop = popularity_scores(artists)
    assert pop["a3"] == 1.0 and pop["a0"] == 0.0
    assert popularity_scores([ArtistProfile("z", "Z", [wd("Q0", "Z")])]) == {"z": 0.0}
    assert auc([0.9, 0.1, 0.5, 0.5], [1, 0, 1, 0]) == pytest.approx(0.875)
    assert auc([1, 1], [1, 1]) == 0.0
    m = ranking_metrics([0.9, 0.8, 0.1], [1, 0, 1], ks=(2, 5))
    assert m["precision_at_2"] == 0.5 and math_isnan(m["precision_at_5"])
    assert m["average_precision"] == pytest.approx((1 + 2 / 3) / 2)


def math_isnan(x: float) -> bool:
    return x != x


def test_affinity_evaluations_run_on_held_out_labels() -> None:
    p = profile()
    wikidata, ulan = synthetic_dataset(200)
    for record in ulan[:100]:
        record.birth_year = 1990
        record.occupations = ["photographers"]
    assert ulan_meets_profile(p, ulan[0])
    report = evaluate_cross_source(p, wikidata, ulan)
    assert report["n"] > 50 and 0 < report["positives"] < report["n"]
    assert set(report) >= {"affinity", "baseline_popularity", "baseline_random_mean_of_20"}
    assert evaluate_references(p, []) is None
    refs = EditorialProfile.from_dict(
        {**json.loads(EXAMPLE_PROFILE.read_text()), "reference_artists": ["wikidata:Q1000"]}
    )
    artists = [ArtistProfile(w.key, w.name, [w]) for w in wikidata[:40]]
    ref_report = evaluate_references(refs, artists)
    assert ref_report is not None and ref_report["positives"] == 1


def test_review_queue_matches_the_published_schema(tmp_path: Path) -> None:
    wikidata, _ = synthetic_dataset(30)
    artists = [ArtistProfile(w.key, w.name, [w]) for w in wikidata]
    for a in artists[:10]:
        a.records[0].birth_year = 1990
    queue = build_queue(artists, profile(), limit=5, generated_at=datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert queue["generated_at"] == "2026-01-02T00:00:00+00:00" and len(queue["items"]) <= 5
    scores = [i["score"] for i in queue["items"]]
    assert scores == sorted(scores, reverse=True) and min(scores) >= 0.3
    jsonschema.validate(queue, json.loads(SCHEMA_PATH.read_text()))
    assert validate_queue(queue) == []
    item = queue["items"][0]
    assert item["status"] == "pending" and item["sources"][0]["url"].startswith("https://www.wikidata.org/wiki/")
    path = write_queue(queue, tmp_path / "q.json")
    assert json.loads(path.read_text()) == queue
    broken = {"schema_version": "0", "items": [{"id": 1, "status": "maybe", "sources": [{}]}]}
    errors = validate_queue(broken)
    assert any("generated_at" in e for e in errors) and any("status" in e for e in errors)
    with pytest.raises(ValueError, match="invalid review queue"):
        write_queue(broken, tmp_path / "bad.json")


def test_cli_end_to_end_on_synthetic_data(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    paths = DataPaths(tmp_path / "data")
    wikidata, ulan = synthetic_dataset(120)
    for record in wikidata[:40]:
        record.birth_year = 1991
    save_jsonl(wikidata, paths.wikidata)
    save_jsonl(ulan, paths.ulan)
    base = ["--data-dir", str(paths.root)]
    with pytest.raises(SystemExit, match="eval-match"):
        main([*base, "match"])
    assert main([*base, "eval-match", "--bootstrap", "20", "--out", str(tmp_path / "m.json")]) == 0
    assert "baseline_exact_name" in capsys.readouterr().out
    assert main([*base, "graph"]) == 0  # runs the matcher itself when no matches are saved yet
    assert (paths.out / "graph.graphml").exists() and paths.matches.exists()
    assert main([*base, "eval-affinity", "--profile", str(EXAMPLE_PROFILE), "--out", str(tmp_path / "a.json")]) == 0
    assert json.loads((tmp_path / "a.json").read_text())["cross_source"]["n"] > 0
    assert main([*base, "all", "--profile", str(EXAMPLE_PROFILE), "--limit", "10"]) == 0
    queue = json.loads((paths.out / "review_queue.json").read_text())
    assert queue["items"] and validate_queue(queue) == []
    assert main([*base, "queue", "--profile", str(EXAMPLE_PROFILE), "--out", str(tmp_path / "q.json")]) == 0
    with pytest.raises(SystemExit, match="fetch"):
        main(["--data-dir", str(tmp_path / "empty"), "graph"])


def test_cli_fetch_uses_polite_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_fetch_all(paths: DataPaths, client: object, **kw: object) -> tuple[int, int]:
        seen.update(kw, client=client, root=paths.root)
        return 0, 0

    monkeypatch.setattr("agent.opendata.cli.fetch_all", fake_fetch_all)
    assert main(["--data-dir", str(tmp_path), "fetch", "--ulan-sample", "5", "--min-year", "1970"]) == 0
    assert seen["ulan_sample"] == 5 and seen["min_year"] == 1970 and seen["root"] == tmp_path
