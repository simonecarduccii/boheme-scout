"""Does the affinity ranking beat popularity at finding artists that fit the editorial line?

Two kinds of held-out labels:

* ``reference``: the profile's ``reference_artists`` (editors' past picks). The
  scorer is configured by hand, never fitted on them, so all of them are held out.
* ``cross_source`` (proxy, works without editorial picks): the scorer sees only the
  Wikidata record; the label is computed from the *Getty ULAN* record of the same
  artist (independent cataloguing of roles, nationality, birth year), on the
  held-out test split of the gold Wikidata-ULAN links. Positive = ULAN says the
  artist meets the profile's media, place and generation criteria.

Baselines: popularity (Wikidata sitelinks) and random order.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from .affinity import EditorialProfile, popularity_scores, score_affinity
from .merge import ArtistProfile
from .records import ArtistRecord
from .sample import split

Scorer = Callable[[ArtistProfile], float]


def auc(scores: Sequence[float], labels: Sequence[int]) -> float:
    """Probability that a random positive outranks a random negative (ties count half)."""
    order = sorted(range(len(scores)), key=lambda i: scores[i])
    ranks = [0.0] * len(scores)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and scores[order[j + 1]] == scores[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    pos = sum(labels)
    neg = len(labels) - pos
    if not pos or not neg:
        return 0.0
    rank_sum = sum(r for r, y in zip(ranks, labels, strict=True) if y)
    return (rank_sum - pos * (pos + 1) / 2) / (pos * neg)


def ranking_metrics(
    scores: Sequence[float], labels: Sequence[int], ks: Sequence[int] = (10, 50, 100)
) -> dict[str, float]:
    order = sorted(range(len(scores)), key=lambda i: (-scores[i], i))
    out = {"auc": auc(scores, labels)}
    hits = 0
    precisions: list[float] = []
    for rank, i in enumerate(order, 1):
        if labels[i]:
            hits += 1
            precisions.append(hits / rank)
    out["average_precision"] = sum(precisions) / max(1, sum(labels))
    for k in ks:
        out[f"precision_at_{k}"] = sum(labels[i] for i in order[:k]) / k if len(order) >= k else float("nan")
    return out


def ulan_meets_profile(profile: EditorialProfile, ulan: ArtistRecord) -> bool:
    """Proxy label from the ULAN record alone: media AND place AND generation criteria."""
    view = ArtistProfile(ulan.key, ulan.name, [ulan])
    result = score_affinity(profile, view, use_network=False)
    media_ok = result.components["media"] > 0 if profile.media else True
    place_ok = result.components["place"] > 0 if profile.places else True
    gen_ok = result.components["generation"] >= 1.0 if (profile.born_from or profile.born_to) else True
    return media_ok and place_ok and gen_ok and ulan.death_year is None


def compare(artists: Sequence[ArtistProfile], labels: Sequence[int], profile: EditorialProfile) -> dict[str, Any]:
    affinity = [score_affinity(profile, a).score for a in artists]
    popularity_map = popularity_scores(artists)
    popularity = [popularity_map[a.id] for a in artists]
    rng = random.Random(13)
    runs = []
    for _ in range(20):
        shuffled = [rng.random() for _ in artists]
        runs.append(ranking_metrics(shuffled, labels))
    random_avg = {k: sum(r[k] for r in runs) / len(runs) for k in runs[0]} if runs else {}
    return {
        "n": len(artists),
        "positives": int(sum(labels)),
        "affinity": ranking_metrics(affinity, labels),
        "baseline_popularity": ranking_metrics(popularity, labels),
        "baseline_random_mean_of_20": random_avg,
    }


def evaluate_cross_source(
    profile: EditorialProfile,
    wikidata: Sequence[ArtistRecord],
    ulan: Sequence[ArtistRecord],
    *,
    test_share: float = 0.5,
) -> dict[str, Any]:
    ulan_by_id = {u.source_id: u for u in ulan if split(u.source_id, test_share) == "test"}
    artists: list[ArtistProfile] = []
    labels: list[int] = []
    for record in wikidata:
        other = ulan_by_id.get(record.external_ids.get("ulan", ""))
        if other is None:
            continue
        artists.append(ArtistProfile(record.key, record.name, [record]))  # the scorer never sees ULAN
        labels.append(int(ulan_meets_profile(profile, other)))
    report = compare(artists, labels, profile)
    report["label"] = "cross_source proxy: ULAN record meets media + place + generation (test split only)"
    return report


def evaluate_references(profile: EditorialProfile, artists: Sequence[ArtistProfile]) -> dict[str, Any] | None:
    if not profile.reference_artists:
        return None
    refs = set(profile.reference_artists)
    labels = [int(a.id in refs or any(f"{s['source']}:{s['id']}" in refs for s in a.sources)) for a in artists]
    report = compare(artists, labels, profile)
    report["label"] = "reference_artists from the profile (editors' picks; never used to configure the scorer)"
    return report


# Declared set of proxy briefs (structural criteria only), fixed before looking at results.
PROXY_BRIEFS = (
    "Fotografia e video, artiste e artisti italiani o europei, nati dopo il 1980",
    "Pittura, artisti europei, nessun limite di età",
    "Scultura e installazione, open call internazionale, nati dopo il 1970",
    "International photography award, open to photographers under 40",
    "Performance e nuovi media, artisti italiani emergenti",
    "Disegno e illustrazione, artisti europei nati dopo il 1975",
)


def evaluate_cross_source_briefs(
    wikidata: Sequence[ArtistRecord],
    ulan: Sequence[ArtistRecord],
    *,
    briefs: Sequence[str] = PROXY_BRIEFS,
    today: date | None = None,
) -> dict[str, Any]:
    """The cross-source proxy over several briefs: more positives, one fixed protocol."""
    from .brief import parse_brief

    per_brief: dict[str, Any] = {}
    for text in briefs:
        profile, _ = parse_brief(text, today=today or date(2026, 12, 11))
        per_brief[text] = evaluate_cross_source(profile, wikidata, ulan)
    usable = [r for r in per_brief.values() if 0 < r["positives"] < r["n"]]
    systems = ("affinity", "baseline_popularity", "baseline_random_mean_of_20")
    macro = {
        s: {m: sum(r[s][m] for r in usable) / len(usable) for m in ("auc", "average_precision", "precision_at_50")}
        for s in systems
    } if usable else {}  # fmt: skip
    return {
        "method": "cross-source proxy (scorer sees Wikidata only, label from ULAN) for each declared brief; "
        "macro mean over briefs with at least one positive",
        "briefs": per_brief,
        "total_positives": sum(r["positives"] for r in per_brief.values()),
        "macro": macro,
    }
