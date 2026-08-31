"""Roster-aware candidate matching and confidence estimation.

Why the roster matters so much
------------------------------
A generic ASR must consider every string in the language.  This application
only ever needs to choose between ~40 known 8-character strings.  That is an
enormous prior, and using it properly is the difference between a tool that
works in a noisy classroom and one that does not.

Two numbers come out of this module and they mean different things:

``fit``
    How well the audio evidence explains a particular roster entry, on
    ``[0, 1]``.  A low ``fit`` for *every* entry means the speaker probably did
    not say a roll number at all -- the right response is to reject, not to
    pick the least-bad option.

``posterior``
    How much better the best entry is than its rivals.  A perfect ``fit``
    shared by two students is *not* a confident match.

Confidence multiplies a gated ``fit`` by the ``posterior``, so both failure
modes -- "that wasn't a roll number" and "it was one of these two" -- lower
confidence for the right reason.  Section 32 of the specification is explicit
that marking the wrong student is worse than marking nobody, and this is where
that principle is actually implemented.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set

from app.matching.confusion import ConfusionModel, DEFAULT_MODEL
from app.matching.distance import similarity
from app.matching.lattice import Lattice, best_char

#: ``fit`` below this is treated as "the audio does not explain this entry".
FIT_FLOOR = 0.40
#: ``fit`` at or above this is treated as a clean acoustic explanation.
FIT_GOOD = 0.80
#: Temperature applied to the log-likelihood before normalising.  Values below
#: 1.0 sharpen the posterior, i.e. "trust the acoustic evidence".  0.5 was
#: chosen by sweeping ``scripts/eval_matching.py`` over the synthetic set; it
#: is exposed as a setting rather than frozen here.
EVIDENCE_TEMPERATURE = 0.5
#: How much the ASR's own acoustic confidence is allowed to move the result.
#: Kept small: the roster prior is a far stronger signal than Whisper's
#: average log-probability, which is only loosely calibrated on 8-character
#: utterances.
ASR_WEIGHT = 0.15
#: Penalty applied per uninterpretable token in the transcript.
UNKNOWN_TOKEN_PENALTY = 0.12


@dataclass
class Candidate:
    """One roster entry scored against the current lattice."""

    roll_number: str
    name: Optional[str] = None
    fit: float = 0.0
    posterior: float = 0.0
    confidence: float = 0.0
    #: Positions where the lattice's best character differs from this entry.
    mismatches: List[int] = field(default_factory=list)

    def to_json(self) -> Dict:
        return {
            "roll_number": self.roll_number,
            "name": self.name,
            "fit": round(self.fit, 4),
            "posterior": round(self.posterior, 4),
            "confidence": round(self.confidence, 4),
            "mismatches": self.mismatches,
        }


@dataclass
class MatchResult:
    """Everything the decision layer and the debug panel need."""

    normalized: str
    candidates: List[Candidate]
    lattice_length: int
    unknown_tokens: List[str] = field(default_factory=list)
    dropped_tokens: List[str] = field(default_factory=list)
    length_ok: bool = True
    quality_penalty: float = 0.0
    #: Confidence attributable to acoustic evidence alone, *before* the roster
    #: posterior is applied.  High evidence with a split posterior means "it
    #: was one of these two"; low evidence means "that wasn't a roll number".
    #: The distinction decides whether the user is prompted or ignored.
    evidence: float = 0.0

    @property
    def best(self) -> Optional[Candidate]:
        return self.candidates[0] if self.candidates else None

    @property
    def margin(self) -> float:
        """Confidence gap between the top two candidates."""
        if len(self.candidates) < 2:
            return self.candidates[0].confidence if self.candidates else 0.0
        return self.candidates[0].confidence - self.candidates[1].confidence

    def to_json(self) -> Dict:
        return {
            "normalized": self.normalized,
            "lattice_length": self.lattice_length,
            "length_ok": self.length_ok,
            "unknown_tokens": self.unknown_tokens,
            "dropped_tokens": self.dropped_tokens,
            "quality_penalty": round(self.quality_penalty, 4),
            "evidence": round(self.evidence, 4),
            "margin": round(self.margin, 4),
            "candidates": [c.to_json() for c in self.candidates],
        }


def _gate(fit: float) -> float:
    """Map ``fit`` onto ``[0, 1]``, zeroing anything that fails the floor."""
    if fit <= FIT_FLOOR:
        return 0.0
    if fit >= FIT_GOOD:
        return 1.0
    return (fit - FIT_FLOOR) / (FIT_GOOD - FIT_FLOOR)


def _positional_loglik(
    lattice: Lattice, roll: str, model: ConfusionModel
) -> tuple[float, List[int]]:
    """Log-likelihood that ``roll`` was spoken, given the lattice.

    Returns the *sum* of per-position log-likelihoods (not the mean).  The sum
    is what a posterior needs; the caller divides by the length separately to
    get the geometric-mean ``fit`` used for gating.  Conflating the two was the
    original calibration bug here: averaging dilutes a single decisive
    mismatch across all eight positions, which made near-neighbour roster
    entries look far more plausible than they are.
    """
    log_total = 0.0
    mismatches: List[int] = []
    for idx, dist in enumerate(lattice.positions):
        true_char = roll[idx]
        # The lattice may hold several readings for this position; take the one
        # that best explains the roster character, weighted by its own mass.
        best = max(
            (weight * model.score(true_char, heard) for heard, weight in dist.items()),
            default=0.0,
        )
        log_total += math.log(max(best, 1e-9))
        if best_char(dist) != true_char:
            mismatches.append(idx)
    return log_total, mismatches


def _distance_loglik(
    normalized: str, roll: str, model: ConfusionModel
) -> tuple[float, List[int]]:
    """Fallback for length mismatches, via confusion-weighted edit distance.

    The similarity is converted into a comparable log-likelihood by treating it
    as a per-character geometric mean over the roster-entry length, so both
    scoring paths feed the same posterior.
    """
    score = max(similarity(normalized, roll, model), 1e-9)
    mismatches = [
        i for i in range(min(len(normalized), len(roll))) if normalized[i] != roll[i]
    ]
    return math.log(score) * len(roll), mismatches


def match(
    lattice: Lattice,
    roster: Sequence,
    *,
    model: ConfusionModel = DEFAULT_MODEL,
    asr_confidence: float = 1.0,
    top_k: int = 5,
    roll_lengths: Optional[Iterable[int]] = None,
) -> MatchResult:
    """Score every roster entry against ``lattice`` and rank the candidates.

    ``roster`` may be a sequence of strings or of objects exposing
    ``roll_number`` and ``name`` attributes (or dicts with those keys).
    """
    normalized = lattice.best_path
    entries = [_coerce_entry(e) for e in roster]
    # A roster may legitimately mix formats, so "the right length" is a set.
    # Falling back to the lengths present in the roster means a caller that
    # passes nothing still gets sensible behaviour.
    valid_lengths: Set[int] = {int(n) for n in (roll_lengths or [])}
    if not valid_lengths:
        valid_lengths = {len(roll) for roll, _ in entries if roll}
    length_ok = len(lattice) in valid_lengths if valid_lengths else True

    result = MatchResult(
        normalized=normalized,
        candidates=[],
        lattice_length=len(lattice),
        unknown_tokens=list(lattice.unknown_tokens),
        dropped_tokens=list(lattice.dropped_tokens),
        length_ok=length_ok,
    )
    if not entries or not lattice.positions:
        return result

    # Transcript-quality penalty: uninterpretable tokens are evidence that the
    # speaker said something other than a bare roll number.
    penalty = min(0.6, UNKNOWN_TOKEN_PENALTY * len(lattice.unknown_tokens))
    result.quality_penalty = penalty

    scored: List[Candidate] = []
    logliks: List[float] = []
    for roll, name in entries:
        # Positional scoring whenever *this* entry is the same length as the
        # lattice -- decided per candidate, not globally, so a mixed-length
        # roster scores its 7- and 8-character entries each the right way.
        if len(roll) == len(lattice):
            loglik, mismatches = _positional_loglik(lattice, roll, model)
            span = len(lattice.positions)
        else:
            loglik, mismatches = _distance_loglik(normalized, roll, model)
            span = len(roll)
        logliks.append(loglik)
        scored.append(
            Candidate(
                roll_number=roll,
                name=name,
                fit=math.exp(loglik / max(1, span)),
                mismatches=mismatches,
            )
        )

    # Posterior over the roster.  Softmax over tempered log-likelihoods, with
    # the max subtracted for numerical stability.
    temperature = max(1e-3, EVIDENCE_TEMPERATURE)
    peak = max(logliks)
    weights = [math.exp((ll - peak) / temperature) for ll in logliks]
    total = sum(weights) or 1.0
    asr_factor = (1.0 - ASR_WEIGHT) + ASR_WEIGHT * _clamp(asr_confidence)

    for cand, weight in zip(scored, weights):
        cand.posterior = weight / total
        cand.confidence = _clamp(
            _gate(cand.fit) * cand.posterior * asr_factor * (1.0 - penalty)
        )

    scored.sort(key=lambda c: (-c.confidence, -c.fit, c.roll_number))
    result.candidates = scored[:top_k]
    result.evidence = _clamp(
        _gate(scored[0].fit) * asr_factor * (1.0 - penalty)
    )
    return result


def _coerce_entry(entry) -> tuple[str, Optional[str]]:
    if isinstance(entry, str):
        return entry.upper(), None
    if isinstance(entry, dict):
        return str(entry["roll_number"]).upper(), entry.get("name")
    return str(getattr(entry, "roll_number")).upper(), getattr(entry, "name", None)


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))
