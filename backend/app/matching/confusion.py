"""Character confusion model with Bayesian updating from user corrections.

The model answers one question: *given that the true character is ``t``, how
plausible is it that the pipeline produced ``h``?*

It starts from a hand-seeded prior (the classic ``O``/``0``, ``I``/``1``,
``S``/``5`` families plus a phonetic rhyme-class fallback) and moves towards
the individual speaker as they correct mistakes.  Every correction the user
makes is a labelled training example; over a term of attendance sessions that
is a meaningful amount of supervision for a model this small.

Updating is Dirichlet-style.  ``PRIOR_STRENGTH`` acts as a pseudo-count, so a
single correction nudges the model instead of overturning it -- important,
because a user who mis-clicks once should not permanently teach the system that
``M`` sounds like ``7``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, Mapping, MutableMapping, Tuple

from app.matching.vocab import RHYME_CLASSES

Pair = Tuple[str, str]  # (true_char, heard_char)

#: Hand-seeded confusion strengths.  Values are *relative likelihoods* against
#: a self-match of 1.0, not probabilities.
SEED_CONFUSIONS: Dict[Pair, float] = {}


def _seed(a: str, b: str, strength: float, *, symmetric: bool = True) -> None:
    SEED_CONFUSIONS[(a, b)] = strength
    if symmetric:
        SEED_CONFUSIONS[(b, a)] = strength


# Visual / acoustic confusions that dominate spoken alphanumeric IDs.
# Values are P(heard | true) relative to a self-match of 1.0.  They are
# deliberately conservative: an inflated confusion value makes the posterior
# mushy, which shows up as "please confirm" prompts on utterances that were
# actually unambiguous.
_seed("O", "0", 0.50)
_seed("I", "1", 0.42)
_seed("M", "N", 0.34)
_seed("D", "T", 0.32)
_seed("L", "1", 0.28)
_seed("S", "5", 0.26)
_seed("B", "8", 0.24)
_seed("Z", "2", 0.24)
_seed("G", "J", 0.24)
_seed("P", "B", 0.22)
_seed("V", "B", 0.20)
_seed("E", "B", 0.18)
_seed("A", "8", 0.18)
_seed("C", "Z", 0.16)
_seed("F", "S", 0.16)
_seed("X", "S", 0.14)
_seed("3", "E", 0.14)
_seed("Y", "I", 0.14)
_seed("Q", "U", 0.14)
_seed("J", "K", 0.14)
_seed("K", "A", 0.12)
_seed("G", "E", 0.12)
_seed("T", "E", 0.12)
_seed("V", "E", 0.12)
_seed("P", "E", 0.12)
_seed("D", "E", 0.12)
_seed("C", "E", 0.12)
_seed("W", "U", 0.12)
_seed("H", "8", 0.10)
_seed("9", "5", 0.08)
_seed("4", "0", 0.08)
_seed("N", "9", 0.08)
_seed("R", "A", 0.08)
_seed("6", "5", 0.07)
_seed("7", "6", 0.06)

#: Similarity granted to two characters that merely share a rhyme class.
RHYME_FLOOR = 0.05
#: Floor for two characters with nothing in common -- never zero, so a single
#: bad position cannot veto an otherwise perfect match outright.
UNRELATED_FLOOR = 0.006
#: Dirichlet pseudo-count for the seeded prior.
PRIOR_STRENGTH = 12.0
#: How much probability mass a fully-learned confusion may reach.
MAX_LEARNED = 0.75

_RHYME_LOOKUP: Dict[str, int] = {}
for _idx, _cls in enumerate(RHYME_CLASSES):
    for _ch in _cls:
        _RHYME_LOOKUP.setdefault(_ch, _idx)


def _rhyme_similar(a: str, b: str) -> bool:
    ia, ib = _RHYME_LOOKUP.get(a), _RHYME_LOOKUP.get(b)
    return ia is not None and ia == ib


def seed_score(true_char: str, heard_char: str) -> float:
    """Prior likelihood of hearing ``heard_char`` when ``true_char`` was said."""
    if true_char == heard_char:
        return 1.0
    explicit = SEED_CONFUSIONS.get((true_char, heard_char))
    if explicit is not None:
        return explicit
    if _rhyme_similar(true_char, heard_char):
        return RHYME_FLOOR
    return UNRELATED_FLOOR


@dataclass
class ConfusionModel:
    """Seeded confusion prior, optionally refined by observed corrections.

    ``counts[(true, heard)]`` accumulates evidence from user corrections.  The
    model is intentionally cheap to construct so it can be rebuilt per request
    from the database without a caching layer.
    """

    counts: MutableMapping[Pair, float] = field(
        default_factory=lambda: defaultdict(float)
    )
    prior_strength: float = PRIOR_STRENGTH

    # -- construction ------------------------------------------------------
    @classmethod
    def from_counts(cls, rows: Iterable[Tuple[str, str, float]]) -> "ConfusionModel":
        model = cls()
        for true_char, heard_char, count in rows:
            model.counts[(true_char.upper(), heard_char.upper())] += float(count)
        return model

    # -- inference ---------------------------------------------------------
    def score(self, true_char: str, heard_char: str) -> float:
        """Posterior likelihood of ``heard_char`` given ``true_char``.

        Returns a value in ``(0, 1]`` where 1.0 means "identical".
        """
        true_char = true_char.upper()
        heard_char = heard_char.upper()
        prior = seed_score(true_char, heard_char)
        if true_char == heard_char:
            return 1.0

        observed = self.counts.get((true_char, heard_char), 0.0)
        if observed <= 0.0:
            return prior

        # Total evidence involving this true character, so a character the user
        # never mispronounces is not dragged around by another character's data.
        total = sum(
            c for (t, _h), c in self.counts.items() if t == true_char
        )
        posterior = (self.prior_strength * prior + observed) / (
            self.prior_strength + total
        )
        return min(MAX_LEARNED, max(prior, posterior))

    def observe(self, true_char: str, heard_char: str, weight: float = 1.0) -> None:
        """Record that ``heard_char`` was produced when ``true_char`` was meant."""
        if not true_char or not heard_char:
            return
        if true_char == heard_char:
            return
        self.counts[(true_char.upper(), heard_char.upper())] += weight

    def observe_correction(self, heard: str, truth: str, weight: float = 1.0) -> None:
        """Learn from a whole correction pair, aligned position by position.

        Only equal-length pairs are aligned positionally; unequal lengths are
        ignored rather than guessed at, because a bad alignment teaches the
        model nonsense.
        """
        heard = (heard or "").upper()
        truth = (truth or "").upper()
        if len(heard) != len(truth) or not heard:
            return
        for h, t in zip(heard, truth):
            self.observe(t, h, weight)

    def top_confusions(self, limit: int = 20) -> list[dict]:
        """Learned confusions, strongest first -- surfaced in the debug panel."""
        items = sorted(self.counts.items(), key=lambda kv: -kv[1])[:limit]
        return [
            {
                "true_char": t,
                "heard_char": h,
                "count": c,
                "prior": round(seed_score(t, h), 4),
                "posterior": round(self.score(t, h), 4),
            }
            for (t, h), c in items
        ]

    def as_rows(self) -> list[Tuple[str, str, float]]:
        return [(t, h, c) for (t, h), c in self.counts.items()]


#: A module-level default used where no personalisation is available.
DEFAULT_MODEL = ConfusionModel()
