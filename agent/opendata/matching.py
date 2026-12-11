"""Identity resolution across sources: same artist in Wikidata and ULAN?

Pipeline: name normalisation -> blocking (shared first/last name token) ->
pairwise features (names, dates, places, nationality, roles, external ids) ->
a small logistic-regression scorer -> one-to-one greedy assignment above a
threshold.

The baseline, :class:`ExactNameMatcher`, links every pair whose normalised
preferred names are identical.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from .records import ArtistRecord

_PARENS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_NON_ALNUM = re.compile(r"[^0-9a-z]+")
_MAX_VARIANTS = 12


def normalize_name(name: str) -> str:
    """Lower-case ASCII, no accents/punctuation/qualifiers; "Surname, Given" is turned around."""
    text = _PARENS.sub(" ", name)
    if text.count(",") == 1:
        surname, given = (part.strip() for part in text.split(","))
        if surname and given:
            text = f"{given} {surname}"
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _NON_ALNUM.sub(" ", text.lower()).strip()


def name_variants(record: ArtistRecord) -> list[str]:
    seen: dict[str, None] = {}
    for raw in [record.name, *record.aliases]:
        norm = normalize_name(raw)
        if norm and len(norm) >= 3:
            seen.setdefault(norm, None)
        if len(seen) >= _MAX_VARIANTS:
            break
    return list(seen)


def _sorted_tokens(text: str) -> str:
    return " ".join(sorted(text.split()))


def name_similarity(a: str, b: str) -> float:
    """Token-order-insensitive similarity in [0, 1]."""
    if a == b:
        return 1.0
    return max(SequenceMatcher(None, a, b).ratio(), SequenceMatcher(None, _sorted_tokens(a), _sorted_tokens(b)).ratio())


def _norm_label(text: str) -> str:
    return normalize_name(text)


def _role(text: str) -> str:
    """'painters (artists)' -> 'painter'; 'video artist' -> 'video artist'."""
    norm = normalize_name(text)
    return norm[:-1] if norm.endswith("s") and not norm.endswith("ss") else norm


FEATURES = (
    "name_sim",
    "name_exact",
    "pref_exact",
    "birth_equal",
    "birth_close",
    "birth_conflict",
    "birth_missing",
    "death_conflict",
    "nationality_match",
    "nationality_conflict",
    "birthplace_match",
    "role_overlap",
)
NAME_FEATURES = ("name_sim", "name_exact", "pref_exact")


def pair_features(left: ArtistRecord, right: ArtistRecord) -> dict[str, float]:
    lv, rv = name_variants(left), name_variants(right)
    best = max((name_similarity(a, b) for a in lv for b in rv), default=0.0)
    exact = float(bool(set(lv) & set(rv)))
    pref = float(normalize_name(left.name) == normalize_name(right.name) != "")
    f = dict.fromkeys(FEATURES, 0.0)
    f.update(name_sim=best, name_exact=exact, pref_exact=pref)
    if left.birth_year is not None and right.birth_year is not None:
        diff = abs(left.birth_year - right.birth_year)
        f["birth_equal"] = float(diff == 0)
        f["birth_close"] = float(diff == 1)
        f["birth_conflict"] = float(diff > 1)
    else:
        f["birth_missing"] = 1.0
    if left.death_year is not None and right.death_year is not None:
        f["death_conflict"] = float(abs(left.death_year - right.death_year) > 1)
    ln = {_norm_label(n).split(" ")[0] for n in left.nationalities if n}
    rn = {_norm_label(n).split(" ")[0] for n in right.nationalities if n}
    if ln and rn:
        f["nationality_match"] = float(bool(ln & rn))
        f["nationality_conflict"] = float(not ln & rn)
    if left.birth_place and right.birth_place:
        f["birthplace_match"] = float(_norm_label(left.birth_place) == _norm_label(right.birth_place))
    lr, rr = {_role(o) for o in left.occupations}, {_role(o) for o in right.occupations}
    if lr and rr:
        f["role_overlap"] = len(lr & rr) / len(lr | rr)
    return f


# -- blocking -------------------------------------------------------------------------
def blocking_keys(record: ArtistRecord) -> set[str]:
    keys: set[str] = set()
    for variant in name_variants(record):
        tokens = variant.split()
        keys.add(tokens[0])
        keys.add(tokens[-1])
    return {k for k in keys if len(k) >= 2}


def candidate_pairs(
    left: Sequence[ArtistRecord], right: Sequence[ArtistRecord], *, min_name_sim: float = 0.6
) -> list[tuple[int, int]]:
    """Index pairs (i in left, j in right) sharing a first/last name token and similar enough by name."""
    index: dict[str, list[int]] = defaultdict(list)
    for j, record in enumerate(right):
        for key in blocking_keys(record):
            index[key].append(j)
    right_variants = [name_variants(r) for r in right]
    pairs: list[tuple[int, int]] = []
    for i, record in enumerate(left):
        candidates: set[int] = set()
        for key in blocking_keys(record):
            candidates.update(index.get(key, ()))
        if not candidates:
            continue
        lv = name_variants(record)
        for j in sorted(candidates):
            if any(name_similarity(a, b) >= min_name_sim for a in lv for b in right_variants[j]):
                pairs.append((i, j))
    return pairs


# -- scoring --------------------------------------------------------------------------
@dataclass
class LogisticModel:
    features: tuple[str, ...] = FEATURES
    weights: list[float] = field(default_factory=list)
    bias: float = 0.0
    threshold: float = 0.5

    def score(self, feats: dict[str, float]) -> float:
        z = self.bias + sum(w * feats[name] for w, name in zip(self.weights, self.features, strict=True))
        return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))

    def fit(
        self,
        rows: Sequence[dict[str, float]],
        labels: Sequence[int],
        *,
        epochs: int = 300,
        lr: float = 0.5,
        l2: float = 1e-3,
    ) -> LogisticModel:
        """Batch gradient descent with class-balanced weights (positives are rare after blocking)."""
        n = len(rows)
        pos = sum(labels) or 1
        neg = (n - sum(labels)) or 1
        sample_w = [n / (2 * pos) if y else n / (2 * neg) for y in labels]
        x = [[r[name] for name in self.features] for r in rows]
        self.weights = [0.0] * len(self.features)
        self.bias = 0.0
        for _ in range(epochs):
            grad = [0.0] * len(self.features)
            grad_b = 0.0
            for xi, yi, wi in zip(x, labels, sample_w, strict=True):
                z = self.bias + sum(w * v for w, v in zip(self.weights, xi, strict=True))
                p = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))
                err = (p - yi) * wi
                grad_b += err
                for k, v in enumerate(xi):
                    grad[k] += err * v
            self.bias -= lr * grad_b / n
            self.weights = [w - lr * (g / n + l2 * w) for w, g in zip(self.weights, grad, strict=True)]
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "features": list(self.features),
            "weights": self.weights,
            "bias": self.bias,
            "threshold": self.threshold,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LogisticModel:
        return cls(tuple(data["features"]), list(data["weights"]), float(data["bias"]), float(data["threshold"]))


@dataclass(frozen=True)
class Match:
    left: str  # record key, e.g. "wikidata:Q1"
    right: str  # e.g. "ulan:500..."
    score: float
    reasons: tuple[str, ...] = ()


def explain(feats: dict[str, float]) -> tuple[str, ...]:
    reasons: list[str] = []
    if feats["name_exact"]:
        reasons.append("same name")
    else:
        reasons.append(f"similar name ({feats['name_sim']:.2f})")
    if feats["birth_equal"]:
        reasons.append("same birth year")
    elif feats["birth_close"]:
        reasons.append("birth year differs by 1")
    elif feats["birth_conflict"]:
        reasons.append("different birth year")
    if feats["nationality_match"]:
        reasons.append("same nationality")
    elif feats["nationality_conflict"]:
        reasons.append("different nationality")
    if feats["birthplace_match"]:
        reasons.append("same birthplace")
    if feats["role_overlap"] > 0:
        reasons.append("shared roles")
    if feats.get("external_id"):
        reasons.append("linked by external id")
    return tuple(reasons)


def assign_one_to_one(scored: Iterable[Match], threshold: float) -> list[Match]:
    """Greedy: best-scoring pairs first, each record used at most once."""
    used_left: set[str] = set()
    used_right: set[str] = set()
    chosen: list[Match] = []
    for match in sorted(scored, key=lambda m: (-m.score, m.left, m.right)):
        if match.score < threshold:
            break
        if match.left in used_left or match.right in used_right:
            continue
        used_left.add(match.left)
        used_right.add(match.right)
        chosen.append(match)
    return chosen


class ScoredMatcher:
    """Blocking + logistic scoring + one-to-one assignment.

    With ``use_external_ids`` a shared external id (e.g. Wikidata P245 = ULAN id)
    links two records outright. Evaluation turns this off, because P245 *is* the gold.
    """

    def __init__(self, model: LogisticModel, *, use_external_ids: bool = True, min_name_sim: float = 0.6) -> None:
        self.model = model
        self.use_external_ids = use_external_ids
        self.min_name_sim = min_name_sim

    def score_pairs(self, left: Sequence[ArtistRecord], right: Sequence[ArtistRecord]) -> list[Match]:
        pairs = set(candidate_pairs(left, right, min_name_sim=self.min_name_sim))
        by_id: dict[tuple[str, str], int] = {(r.source, r.source_id): j for j, r in enumerate(right)}
        linked: set[tuple[int, int]] = set()
        if self.use_external_ids:
            for i, record in enumerate(left):
                for source, ext in record.external_ids.items():
                    j = by_id.get((source, ext))
                    if j is not None:
                        linked.add((i, j))
            pairs |= linked
        matches: list[Match] = []
        for i, j in sorted(pairs):
            feats = pair_features(left[i], right[j])
            score = self.model.score(feats)
            if (i, j) in linked:
                feats["external_id"] = 1.0
                score = 1.0
            matches.append(Match(left[i].key, right[j].key, score, explain(feats)))
        return matches

    def match(self, left: Sequence[ArtistRecord], right: Sequence[ArtistRecord]) -> list[Match]:
        return assign_one_to_one(self.score_pairs(left, right), self.model.threshold)


class ExactNameMatcher:
    """Baseline: same normalised preferred name (every such pair, no tie-breaking)."""

    def match(self, left: Sequence[ArtistRecord], right: Sequence[ArtistRecord]) -> list[Match]:
        index: dict[str, list[ArtistRecord]] = defaultdict(list)
        for record in right:
            index[normalize_name(record.name)].append(record)
        return [
            Match(record.key, other.key, 1.0, ("same normalised name",))
            for record in left
            for other in index.get(normalize_name(record.name), ())
        ]
