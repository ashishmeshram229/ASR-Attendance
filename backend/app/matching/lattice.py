"""Character lattice primitives shared by normalisation and matching.

A *lattice* is the central data structure of this application.  Rather than
collapsing an ASR transcript into a single guessed string (which throws away
information the matcher desperately needs), the normaliser emits, for every
character *position*, a probability distribution over the characters that
position might be.

Example -- the transcript ``"D A two five M oh one six"`` becomes::

    [ {"D": 1.0},
      {"A": 1.0},
      {"2": 1.0},
      {"5": 1.0},
      {"M": 1.0},
      {"0": 0.62, "O": 0.38},   # "oh" is genuinely ambiguous
      {"1": 1.0},
      {"6": 1.0} ]

The roster-aware matcher then scores every roster entry against the whole
lattice, so the ``0`` / ``O`` ambiguity is resolved by the roster instead of by
a coin flip inside the normaliser.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping

#: Distribution over candidate characters for a single position.
CharDist = Dict[str, float]

ALPHABET = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def normalise_dist(dist: Mapping[str, float]) -> CharDist:
    """Return ``dist`` restricted to the legal alphabet and summing to 1.0."""
    cleaned = {
        ch.upper(): float(w)
        for ch, w in dist.items()
        if ch.upper() in ALPHABET and w > 0.0
    }
    total = sum(cleaned.values())
    if total <= 0.0:
        return {}
    return {ch: w / total for ch, w in cleaned.items()}


def certain(ch: str) -> CharDist:
    """A position that is known with certainty."""
    return {ch.upper(): 1.0}


def best_char(dist: CharDist) -> str:
    """The single most likely character for a position (``?`` if empty)."""
    if not dist:
        return "?"
    return max(dist.items(), key=lambda kv: (kv[1], kv[0]))[0]


@dataclass(slots=True)
class Lattice:
    """An ordered sequence of character distributions plus provenance data."""

    positions: List[CharDist] = field(default_factory=list)
    #: Tokens the normaliser could not interpret at all.
    unknown_tokens: List[str] = field(default_factory=list)
    #: Tokens dropped as conversational noise ("okay", "next", ...).
    dropped_tokens: List[str] = field(default_factory=list)

    def __len__(self) -> int:  # pragma: no cover - trivial
        return len(self.positions)

    def __iter__(self) -> Iterable[CharDist]:  # pragma: no cover - trivial
        return iter(self.positions)

    def __getitem__(self, index: int) -> CharDist:  # pragma: no cover - trivial
        return self.positions[index]

    def append(self, dist: Mapping[str, float]) -> None:
        cleaned = normalise_dist(dist)
        if cleaned:
            self.positions.append(cleaned)

    def extend_string(self, text: str) -> None:
        for ch in text:
            if ch.upper() in ALPHABET:
                self.positions.append(certain(ch))

    @property
    def best_path(self) -> str:
        """The most likely single string, used for display and logging."""
        return "".join(best_char(p) for p in self.positions)

    @property
    def is_ambiguous(self) -> bool:
        return any(len(p) > 1 for p in self.positions)

    @property
    def entropy(self) -> float:
        """Mean per-position Shannon entropy -- a cheap uncertainty proxy."""
        if not self.positions:
            return 0.0
        total = 0.0
        for dist in self.positions:
            total += -sum(w * math.log(w) for w in dist.values() if w > 0)
        return total / len(self.positions)

    def to_json(self) -> List[Dict[str, float]]:
        return [dict(sorted(p.items(), key=lambda kv: -kv[1])) for p in self.positions]
