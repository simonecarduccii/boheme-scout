"""Identity resolution and its evaluation, on fictional records."""

from __future__ import annotations

import math

import pytest
from opendata_fixtures import synthetic_dataset

from agent.opendata.eval_match import best_threshold, bootstrap_f1, evaluate, gold_pairs, prf
from agent.opendata.matching import (
    ExactNameMatcher,
    LogisticModel,
    Match,
    ScoredMatcher,
    assign_one_to_one,
    blocking_keys,
    candidate_pairs,
    explain,
    name_similarity,
    name_variants,
    normalize_name,
    pair_features,
)
from agent.opendata.records import ArtistRecord
from agent.opendata.sample import bucket, sample, split


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Rossi, Ada", "ada rossi"),
        ("Élodie  Dürr-Ström", "elodie durr strom"),
        ("Neri, Lena (Italian photographer, born 1980)", "lena neri"),
        ("Studio, Collective, Group", "studio collective group"),
        ("Rossi,", "rossi"),
    ],
)
def test_normalize_name(raw: str, expected: str) -> None:
    assert normalize_name(raw) == expected


def test_variants_similarity_and_blocking() -> None:
    record = ArtistRecord("ulan", "1", "Rossi, Ada", aliases=["Ada Rossi", "A.", "Ada Maria Rossi"])
    assert name_variants(record) == ["ada rossi", "ada maria rossi"]  # "a" too short, duplicates dropped
    assert blocking_keys(record) == {"ada", "rossi"}
    assert name_similarity("ada rossi", "rossi ada") == 1.0
    assert name_similarity("ada rossi", "ada rosi") > 0.9 > name_similarity("ada rossi", "luca bianchi")


def test_pair_features_cover_dates_places_and_roles() -> None:
    a = ArtistRecord(
        "wikidata",
        "Q1",
        "Ada Rossi",
        birth_year=1980,
        death_year=2020,
        birth_place="Turin",
        nationalities=["Italian"],
        occupations=["photographer"],
    )
    b = ArtistRecord(
        "ulan",
        "1",
        "Rossi, Ada",
        birth_year=1981,
        death_year=2010,
        birth_place="Turin",
        nationalities=["Italian (modern)"],
        occupations=["photographers"],
    )
    f = pair_features(a, b)
    assert f["name_exact"] == f["pref_exact"] == 1.0
    assert f["birth_close"] == 1.0 and f["birth_conflict"] == 0.0
    assert f["death_conflict"] == 1.0 and f["nationality_match"] == 1.0 and f["birthplace_match"] == 1.0
    assert f["role_overlap"] == 1.0
    c = ArtistRecord("ulan", "2", "Ada Rossi", birth_year=1950, nationalities=["French"])
    g = pair_features(a, c)
    assert g["birth_conflict"] == 1.0 and g["nationality_conflict"] == 1.0
    assert pair_features(a, ArtistRecord("ulan", "3", "Ada Rossi"))["birth_missing"] == 1.0
    reasons = explain(g)
    assert "different birth year" in reasons and "different nationality" in reasons
    assert "similar name (0.50)" in explain({**g, "name_exact": 0.0, "name_sim": 0.5})


def test_candidate_pairs_need_a_shared_token_and_similar_name() -> None:
    left = [ArtistRecord("wikidata", "Q1", "Ada Rossi"), ArtistRecord("wikidata", "Q2", "Zed Unrelated")]
    right = [ArtistRecord("ulan", "1", "Rossi, Ada"), ArtistRecord("ulan", "2", "Rossi, Bartholomew")]
    assert candidate_pairs(left, right) == [(0, 0)]


def test_logistic_model_learns_and_round_trips() -> None:
    rows = [{"x": float(i % 2)} for i in range(40)]
    labels = [i % 2 for i in range(40)]
    model = LogisticModel(features=("x",)).fit(rows, labels, epochs=200)
    assert model.score({"x": 1.0}) > 0.8 > 0.2 > model.score({"x": 0.0})
    again = LogisticModel.from_dict(model.to_dict())
    assert again.score({"x": 1.0}) == pytest.approx(model.score({"x": 1.0}))
    assert 0.0 <= LogisticModel(features=("x",), weights=[1e6]).score({"x": 1.0}) <= 1.0


def test_one_to_one_assignment_prefers_best_scores() -> None:
    scored = [
        Match("a", "x", 0.9),
        Match("a", "y", 0.8),
        Match("b", "x", 0.85),
        Match("b", "y", 0.7),
        Match("c", "z", 0.1),
    ]
    chosen = assign_one_to_one(scored, threshold=0.5)
    assert {(m.left, m.right) for m in chosen} == {("a", "x"), ("b", "y")}


def test_external_ids_link_outright_and_baseline_matches_every_homonym() -> None:
    wikidata, ulan = synthetic_dataset(12)
    model = LogisticModel(weights=[0.0] * 12, bias=-10.0, threshold=0.5)  # scorer alone would link nothing
    linked = ScoredMatcher(model).match(wikidata, ulan)
    assert len(linked) == len(ulan) and all("linked by external id" in m.reasons for m in linked)
    assert ScoredMatcher(model, use_external_ids=False).match(wikidata, ulan) == []
    baseline = ExactNameMatcher().match(wikidata, ulan)
    assert any(m.left.startswith("wikidata:Q5") for m in baseline)  # a homonym trap fires


def test_prf_bootstrap_and_threshold() -> None:
    gold = {("w1", "u1"), ("w2", "u2")}
    assert prf({("w1", "u1"), ("w3", "u3")}, gold) == {
        "precision": 0.5,
        "recall": 0.5,
        "f1": 0.5,
        "tp": 1,
        "fp": 1,
        "fn": 1,
    }
    assert prf(set(), gold)["f1"] == 0.0
    ci = bootstrap_f1({("w1", "u1")}, gold, ["u1", "u2"], iterations=50)
    assert 0.0 <= ci["f1"][0] <= ci["f1"][1] <= 1.0
    threshold, f1 = best_threshold([Match("w1", "u1", 0.9), Match("w3", "u2", 0.3)], gold)
    assert f1 == pytest.approx(2 / 3) and threshold > 0.3


def test_evaluation_learned_matcher_beats_exact_name_baseline() -> None:
    wikidata, ulan = synthetic_dataset(160)
    assert len(gold_pairs(wikidata, ulan)) == len(ulan)
    report = evaluate(wikidata, ulan, bootstrap=30)
    systems = report["systems"]
    assert systems["learned_full"]["test"]["f1"] > systems["baseline_exact_name"]["test"]["f1"]
    assert systems["learned_full"]["test"]["precision"] > systems["baseline_exact_name"]["test"]["precision"]
    assert report["sizes"]["ulan_dev"] + report["sizes"]["ulan_test"] == len(ulan)
    assert 0.9 <= report["blocking_recall_test"] <= 1.0
    assert report["model"]["features"][0] == "name_sim"


def test_sampling_is_deterministic() -> None:
    assert bucket("x") == bucket("x") and 0 <= bucket("x") < 1
    assert sample(["a", "b", "c", "a"], 2) == sample(["c", "b", "a"], 2)
    shares = [split(str(i)) for i in range(2000)]
    assert math.isclose(shares.count("test") / 2000, 0.5, abs_tol=0.05)
