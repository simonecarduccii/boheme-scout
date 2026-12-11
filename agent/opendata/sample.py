"""Deterministic, hash-based sampling and splits (no RNG state, stable across runs and machines)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable


def bucket(key: str, salt: str = "boheme") -> float:
    """A stable pseudo-random number in [0, 1) for ``key``."""
    digest = hashlib.sha256(f"{salt}:{key}".encode()).hexdigest()
    return int(digest[:12], 16) / float(16**12)


def sample(keys: Iterable[str], n: int, salt: str = "sample") -> list[str]:
    """The ``n`` keys with the smallest hash: a uniform sample that grows monotonically with ``n``."""
    return sorted(set(keys), key=lambda k: bucket(k, salt))[:n]


def split(key: str, test_share: float = 0.5, salt: str = "split") -> str:
    """Return "dev" (used for fitting and thresholds) or "test" (held out, only for the final numbers)."""
    return "test" if bucket(key, salt) < test_share else "dev"
