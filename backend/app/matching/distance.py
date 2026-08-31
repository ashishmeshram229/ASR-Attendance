"""Confusion-weighted edit distance.

Used only when the lattice length does not equal the roll-number length -- the
positional scorer in :mod:`app.matching.matcher` is both faster and more
accurate when lengths agree, because it can use the full distribution at every
position rather than a single best-path character.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Sequence

from app.matching.confusion import ConfusionModel

#: Cost of inserting or deleting a character.  Deliberately high: a length
#: mismatch in a fixed-width identifier is strong evidence of a real problem,
#: whereas a substitution may be a mere ``O``/``0`` slip.
INDEL_COST = 0.95


def weighted_levenshtein(
    heard: str,
    truth: str,
    model: ConfusionModel,
    *,
    indel_cost: float = INDEL_COST,
) -> float:
    """Edit distance where substitution cost is ``1 - confusion_score``."""
    n, m = len(heard), len(truth)
    if n == 0:
        return m * indel_cost
    if m == 0:
        return n * indel_cost

    previous = [j * indel_cost for j in range(m + 1)]
    for i in range(1, n + 1):
        current = [i * indel_cost] + [0.0] * m
        h = heard[i - 1]
        for j in range(1, m + 1):
            t = truth[j - 1]
            sub_cost = 0.0 if h == t else (1.0 - model.score(t, h))
            current[j] = min(
                previous[j] + indel_cost,        # deletion
                current[j - 1] + indel_cost,     # insertion
                previous[j - 1] + sub_cost,      # substitution
            )
        previous = current
    return previous[m]


def similarity(heard: str, truth: str, model: ConfusionModel) -> float:
    """Map weighted edit distance onto ``[0, 1]``, 1.0 being a perfect match."""
    if not heard and not truth:
        return 1.0
    denom = max(len(heard), len(truth)) or 1
    dist = weighted_levenshtein(heard, truth, model)
    return max(0.0, 1.0 - dist / denom)


def plain_levenshtein(a: str, b: str) -> int:
    """Unweighted distance, used for diagnostics and tests."""
    n, m = len(a), len(b)
    if n == 0:
        return m
    if m == 0:
        return n
    previous = list(range(m + 1))
    for i in range(1, n + 1):
        current = [i] + [0] * m
        for j in range(1, m + 1):
            current[j] = min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + (a[i - 1] != b[j - 1]),
            )
        previous = current
    return previous[m]


def common_prefix_len(items: Sequence[str]) -> int:
    """Length of the prefix shared by every string -- used to find roster stems."""
    if not items:
        return 0
    first = items[0]
    for idx, ch in enumerate(first):
        for other in items[1:]:
            if idx >= len(other) or other[idx] != ch:
                return idx
    return len(first)
