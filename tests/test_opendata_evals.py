"""Distractors, multi-brief affinity proxy and theme evaluation (fictional data, fake Ollama)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from opendata_fixtures import synthetic_dataset
from test_opendata_text import FakeOllama

from agent.opendata import cli, eval_theme
from agent.opendata.embeddings import OllamaEmbedder
from agent.opendata.eval_affinity import evaluate_cross_source_briefs
from agent.opendata.eval_match import evaluate
from agent.opendata.eval_theme import GENRES, evaluate_themes, genre_keywords, keyword_score
from agent.opendata.fetch import choose_distractors, fetch_distractors
from agent.opendata.http import Response
from agent.opendata.paths import DataPaths
from agent.opendata.records import ArtistRecord, Relation, load_jsonl, save_jsonl
from agent.opendata.wikitext import ArtistText


def test_choose_distractors_ranks_namesakes_first() -> None:
    pool = [
        ArtistRecord("ulan", "1", "Ada Rossi", relations=[Relation("teacher_of", "ulan:77", "Pupil One")]),
        ArtistRecord("ulan", "2", "Luca Bianchi", relations=[Relation("member_of", "ulan:88", "Group")]),
    ]
    linked = {
        "1": ("Q1", "Ada Rossi"),  # the pool record itself
        "10": ("Q10", "Ada Rossi"),  # namesake
        "11": ("Q11", "Marco Bianchi"),  # same surname
        "12": ("Q12", "Unrelated Person"),
        "13": ("Q13", "Ada Rossi"),  # namesake, but an in-scope artist
    }
    chosen = choose_distractors(pool, {"13"}, linked, 10)
    assert list(chosen) == ["10", "77", "11"]
    assert chosen == {"10": "Q10", "77": "", "11": "Q11"}
    assert len(choose_distractors(pool, set(), linked, 1)) == 1


class DistractorClient:
    requests_sent = 0
    cache_hits = 0

    def post_form(self, url: str, form: dict[str, str], *, accept: str = "") -> Response:
        rows = [{"item": {"value": "http://www.wikidata.org/entity/Q900"}, "label": {"value": "Ada Rossi"},
                 "ulan": {"value": "500999"}}]  # fmt: skip
        return Response(200, json.dumps({"results": {"bindings": rows}}).encode(), {})

    def get(self, url: str, *, accept: str = "") -> Response:
        ulan_id = url.rsplit("/", 1)[-1].removesuffix(".json")
        data = {
            "id": f"x/{ulan_id}",
            "_label": "Rossi, Ada",
            "born": {"timespan": {"begin_of_the_begin": "1890-01-01"}},
        }
        return Response(200, json.dumps(data).encode(), {})


def test_fetch_distractors_and_evaluation_with_them(tmp_path: Path) -> None:
    paths = DataPaths(tmp_path)
    wikidata, ulan = synthetic_dataset(60)
    save_jsonl(wikidata, paths.wikidata)
    save_jsonl(ulan, paths.ulan)
    assert fetch_distractors(paths, DistractorClient(), n=5, log=lambda _m: None) == 1  # type: ignore[arg-type]
    distractor = load_jsonl(paths.distractors)[0]
    assert distractor.external_ids == {"wikidata": "Q900"} and distractor.birth_year == 1890
    namesakes = [
        ArtistRecord("ulan", str(600_000_000 + i), u.name, birth_year=1850, nationalities=["Martian"])
        for i, u in enumerate(ulan)
    ]
    report = evaluate(wikidata, ulan, distractors=[*namesakes, ulan[0]], bootstrap=10)
    sizes = report["sizes"]
    assert sizes["distractors_dev"] + sizes["distractors_test"] == len(namesakes)
    base = report["systems"]["baseline_exact_name"]["test"]
    full = report["systems"]["learned_full"]["test"]
    assert base["fp_on_distractors"] > 0 and full["fp_on_distractors"] < base["fp_on_distractors"]


def test_cross_source_over_declared_briefs() -> None:
    wikidata, ulan = synthetic_dataset(200)
    for i, record in enumerate(ulan):
        record.birth_year = 1990 if i % 2 else 1950
        record.occupations = ["photographers"] if i % 3 else ["painters (artists)"]
    report = evaluate_cross_source_briefs(wikidata, ulan, briefs=("Fotografia, Italia, under 40", "Scultura, Marte"))
    assert report["total_positives"] > 0 and set(report["macro"]) >= {"affinity", "baseline_popularity"}
    assert evaluate_cross_source_briefs(wikidata, ulan, briefs=("Scultura, Marte",))["macro"] == {}


def test_theme_evaluation_with_fake_embeddings() -> None:
    assert genre_keywords("landscape painting") == ("landscape painting", "landscape")
    assert keyword_score("She paints landscapes.", ("landscape",)) == 1.0
    texts, genres_of = {}, {}
    for i in range(30):
        key = f"wikidata:Q{i}"
        if i % 3 == 0:
            texts[key] = "Italian photographer. Her work looks at the landscape and the border of the periphery."
            genres_of[key] = {"Q191163"}
        else:
            texts[key] = "Italian photographer. She makes portrait series of her family."
            genres_of[key] = {"Q134307"}
    embedder = OllamaEmbedder(transport=FakeOllama())
    report = evaluate_themes(
        texts, genres_of, dict.fromkeys(texts, 1), {"Q191163": "depiction of natural scenery"}, embedder
    )
    assert set(report["genres"]) == {"landscape painting", "portrait"}
    landscape = report["genres"]["landscape painting"]
    assert landscape["positives"] == 10 and landscape["embeddings"]["auc"] == 1.0
    assert landscape["query"] == "landscape painting: depiction of natural scenery"
    assert report["macro"]["combined_opencall"]["auc"] > 0.9 and report["population"] == 30
    no_embed = evaluate_themes(texts, genres_of, {}, {}, None)
    assert "embeddings" not in no_embed["genres"]["portrait"]
    assert evaluate_themes({}, {}, {}, {}, None)["macro"] == {}


def test_collect_theme_data_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [
        {
            "item": {"value": "http://www.wikidata.org/entity/Q1"},
            "genre": {"value": f"http://www.wikidata.org/entity/{g}"},
            "genreDesc": {"value": "a genre"},
            "sitelinks": {"value": "4"},
        }
        for g in ("Q134307", "Q191163")
    ] + [
        {
            "item": {"value": "http://www.wikidata.org/entity/Q2"},
            "genre": {"value": "http://www.wikidata.org/entity/Q134307"},
        }
    ]

    def fake_run_query(client: Any, query: str, endpoint: str = "") -> list[dict[str, str]]:
        assert all(f"wd:{g}" in query for g in GENRES)
        return [{k: v["value"] for k, v in r.items()} for r in rows]

    monkeypatch.setattr(eval_theme, "run_query", fake_run_query)
    monkeypatch.setattr(
        eval_theme,
        "collect_texts",
        lambda client, items, langs: {
            "wikidata:Q1": ArtistText("Portraits.", "Wikipedia (en)"),
            "wikidata:Q2": ArtistText("", "Wikidata"),
        },
    )
    texts, genres_of, popularity, descriptions = eval_theme.collect_theme_data(None, log=lambda _m: None)  # type: ignore[arg-type]
    assert texts == {"wikidata:Q1": "Portraits."} and genres_of["wikidata:Q1"] == {"Q134307", "Q191163"}
    assert popularity == {"wikidata:Q1": 4, "wikidata:Q2": 0} and descriptions["Q134307"] == "a genre"

    many = {f"wikidata:Q{i}": ("landscape border" if i % 2 else "portrait family") for i in range(20)}
    genres = {k: ({"Q191163"} if "landscape" in t else {"Q134307"}) for k, t in many.items()}
    monkeypatch.setattr(cli, "collect_theme_data", lambda client: (many, genres, {}, {}))
    monkeypatch.setattr(cli, "OllamaEmbedder", lambda **kw: OllamaEmbedder(transport=FakeOllama()))
    out = tmp_path / "theme.json"
    assert cli.main(["--data-dir", str(tmp_path), "eval-theme", "--out", str(out)]) == 0
    assert "macro AUC" in capsys.readouterr().out and json.loads(out.read_text())["population"] == 20

    calls: dict[str, Any] = {}
    monkeypatch.setattr(cli, "fetch_distractors", lambda paths, client, n: calls.update(n=n) or 0)
    wikidata, ulan = synthetic_dataset(10)
    save_jsonl(wikidata, DataPaths(tmp_path).wikidata)
    save_jsonl(ulan, DataPaths(tmp_path).ulan)
    assert cli.main(["--data-dir", str(tmp_path), "fetch-distractors", "--n", "7"]) == 0 and calls == {"n": 7}
