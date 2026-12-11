"""Evaluate identity resolution against real gold links: Wikidata P245 -> ULAN id.

Protocol (no tuning on test):

* ULAN records are split by a hash of their id into ``dev`` and ``test`` (50/50).
* Wikidata records lose their external ids before matching (P245 is the gold).
* On ``dev``: fit the logistic scorer, then pick the threshold that maximises F1.
* On ``test``: report precision / recall / F1 for the baseline (same normalised
  name), a name-only learned matcher (ablation) and the full matcher, with
  bootstrap 95% intervals (resampling ULAN records).

Every ULAN record in the pool was reached through some Wikidata item's P245,
so each predicted pair can be judged: it is right only if it is a gold link.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import Any

from .matching import (
    FEATURES,
    NAME_FEATURES,
    ExactNameMatcher,
    LogisticModel,
    Match,
    assign_one_to_one,
    candidate_pairs,
    pair_features,
)
from .records import ArtistRecord
from .sample import split

Pair = tuple[str, str]


def gold_pairs(wikidata: Iterable[ArtistRecord], ulan: Iterable[ArtistRecord]) -> set[Pair]:
    pool = {u.source_id for u in ulan}
    return {(w.key, f"ulan:{w.external_ids['ulan']}") for w in wikidata if w.external_ids.get("ulan") in pool}


def prf(predicted: set[Pair], gold: set[Pair]) -> dict[str, float]:
    tp = len(predicted & gold)
    fp = len(predicted - gold)
    fn = len(gold - predicted)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "tp": tp, "fp": fp, "fn": fn}


def bootstrap_f1(
    predicted: set[Pair], gold: set[Pair], right_keys: Sequence[str], *, iterations: int = 500, seed: int = 7
) -> dict[str, list[float]]:
    """95% intervals, resampling right-hand (ULAN) records with replacement."""
    rng = random.Random(seed)
    pred_by: dict[str, set[Pair]] = defaultdict(set)
    gold_by: dict[str, set[Pair]] = defaultdict(set)
    for pair in predicted:
        pred_by[pair[1]].add(pair)
    for pair in gold:
        gold_by[pair[1]].add(pair)
    stats: dict[str, list[float]] = {"precision": [], "recall": [], "f1": []}
    for _ in range(iterations):
        tp = fp = fn = 0
        for key in rng.choices(right_keys, k=len(right_keys)):
            p, g = pred_by.get(key, set()), gold_by.get(key, set())
            tp += len(p & g)
            fp += len(p - g)
            fn += len(g - p)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        stats["precision"].append(precision)
        stats["recall"].append(recall)
        stats["f1"].append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    out: dict[str, list[float]] = {}
    for name, values in stats.items():
        values.sort()
        out[name] = [values[int(0.025 * (len(values) - 1))], values[int(0.975 * (len(values) - 1))]]
    return out


def best_threshold(scored: Sequence[Match], gold: set[Pair]) -> tuple[float, float]:
    best = (0.5, -1.0)
    for step in range(5, 100, 5):
        threshold = step / 100
        chosen = {(m.left, m.right) for m in assign_one_to_one(scored, threshold)}
        f1 = prf(chosen, gold)["f1"]
        if f1 > best[1]:
            best = (threshold, f1)
    return best


def evaluate(
    wikidata: Sequence[ArtistRecord],
    ulan: Sequence[ArtistRecord],
    *,
    distractors: Sequence[ArtistRecord] = (),
    test_share: float = 0.5,
    bootstrap: int = 500,
    log: Callable[[str], None] = lambda _msg: None,
) -> dict[str, Any]:
    """``distractors``: ULAN-only records (no in-scope Wikidata artist is them), split like the pool.

    Any pair that links a Wikidata artist to a distractor is a false positive.
    """
    stripped = [replace(w, external_ids={}) for w in wikidata]
    gold_pool = {name: [u for u in ulan if split(u.source_id, test_share) == name] for name in ("dev", "test")}
    gold = {name: gold_pairs(wikidata, pool) for name, pool in gold_pool.items()}
    pool_ids = {u.source_id for u in ulan}
    extra = [d for d in distractors if d.source_id not in pool_ids]
    ulan = [*ulan, *extra]
    parts = {name: [u for u in ulan if split(u.source_id, test_share) == name] for name in ("dev", "test")}
    distractor_keys = {d.key for d in extra}

    pairs = candidate_pairs(stripped, ulan)
    log(f"match-eval: {len(pairs)} candidate pairs")
    rows = {name: [] for name in parts}  # type: dict[str, list[tuple[Pair, dict[str, float]]]]
    for i, j in pairs:
        rows[split(ulan[j].source_id, test_share)].append(
            ((stripped[i].key, ulan[j].key), pair_features(stripped[i], ulan[j]))
        )

    systems: dict[str, dict[str, Any]] = {}
    models: dict[str, LogisticModel] = {}
    for system, features in (("learned_name_only", NAME_FEATURES), ("learned_full", FEATURES)):
        dev_rows = rows["dev"]
        model = LogisticModel(features=features).fit(
            [f for _, f in dev_rows], [int(pair in gold["dev"]) for pair, _ in dev_rows]
        )
        dev_scored = [Match(p[0], p[1], model.score(f)) for p, f in dev_rows]
        model.threshold, dev_f1 = best_threshold(dev_scored, gold["dev"])
        test_scored = [Match(p[0], p[1], model.score(f)) for p, f in rows["test"]]
        predicted = {(m.left, m.right) for m in assign_one_to_one(test_scored, model.threshold)}
        systems[system] = {"dev_f1": dev_f1, "test": prf(predicted, gold["test"]), "predicted": predicted}
        models[system] = model

    test_pool = parts["test"]
    baseline = {(m.left, m.right) for m in ExactNameMatcher().match(stripped, test_pool)}
    systems["baseline_exact_name"] = {"test": prf(baseline, gold["test"]), "predicted": baseline}

    right_keys = [u.key for u in test_pool]
    for result in systems.values():
        result["test"]["fp_on_distractors"] = sum(1 for _, right in result["predicted"] if right in distractor_keys)
        result["test_ci95"] = bootstrap_f1(result.pop("predicted"), gold["test"], right_keys, iterations=bootstrap)

    test_candidates = {p for p, _ in rows["test"]}
    report: dict[str, Any] = {
        "protocol": "dev/test split by hash of ULAN id; fit and threshold on dev only; test held out",
        "gold": "Wikidata P245 (ULAN id) links; P245 hidden from the matcher",
        "distractors": "ULAN-only records: namesakes and same-surname people linked to out-of-scope Wikidata "
        "items, plus people related to pool artists; every link to one is a false positive",
        "sizes": {
            "wikidata_records": len(wikidata),
            "ulan_dev": len(parts["dev"]),
            "ulan_test": len(test_pool),
            "distractors_dev": sum(1 for u in parts["dev"] if u.key in distractor_keys),
            "distractors_test": sum(1 for u in parts["test"] if u.key in distractor_keys),
            "gold_dev": len(gold["dev"]),
            "gold_test": len(gold["test"]),
            "candidate_pairs_test": len(test_candidates),
        },
        "blocking_recall_test": len(test_candidates & gold["test"]) / len(gold["test"]) if gold["test"] else 0.0,
        "systems": systems,
        "model": models["learned_full"].to_dict(),
    }
    return report
