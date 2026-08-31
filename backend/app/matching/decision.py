"""Turning a ranked candidate list into an attendance decision.

The ordering of the checks in :func:`decide` encodes the safety policy from
section 32 of the specification:

1. Never mark a student twice.
2. Never mark automatically unless confidence *and* margin are both comfortable.
3. When in doubt, ask a human -- an unanswered prompt costs a second, a wrong
   mark costs a student their attendance.

All thresholds are configuration, not constants, and the defaults shipped here
are starting points validated against the synthetic evaluation set rather than
claims of optimality.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Iterable, List, Optional, Set

from app.matching.matcher import Candidate, MatchResult


class Decision(str, Enum):
    """What the system proposes to do with a recognition."""

    AUTO_CONFIRMED = "auto_confirmed"
    NEEDS_CONFIRMATION = "needs_confirmation"
    AMBIGUOUS = "ambiguous"
    ALREADY_PRESENT = "already_present"
    NO_MATCH = "no_match"
    INVALID_FORMAT = "invalid_format"
    EMPTY = "empty"


#: Decisions that mark attendance without a human in the loop.
AUTOMATIC = {Decision.AUTO_CONFIRMED}
#: Decisions that put a prompt in front of the user.
INTERACTIVE = {Decision.NEEDS_CONFIRMATION, Decision.AMBIGUOUS}


@dataclass
class DecisionThresholds:
    """Confidence policy.  Every field is user-configurable."""

    auto_confirm: float = 0.95
    confirm_floor: float = 0.80
    min_margin: float = 0.25
    auto_confirm_enabled: bool = True

    def validate(self) -> None:
        if not 0.0 <= self.confirm_floor <= 1.0:
            raise ValueError("confirm_floor must be between 0 and 1")
        if not 0.0 <= self.auto_confirm <= 1.0:
            raise ValueError("auto_confirm must be between 0 and 1")
        if self.auto_confirm < self.confirm_floor:
            raise ValueError("auto_confirm must be >= confirm_floor")
        if not 0.0 <= self.min_margin <= 1.0:
            raise ValueError("min_margin must be between 0 and 1")


@dataclass
class DecisionResult:
    decision: Decision
    candidate: Optional[Candidate]
    confidence: float
    margin: float
    alternatives: List[Candidate]
    reason: str

    @property
    def marks_attendance(self) -> bool:
        return self.decision in AUTOMATIC

    @property
    def requires_user(self) -> bool:
        return self.decision in INTERACTIVE

    def to_json(self) -> Dict:
        return {
            "decision": self.decision.value,
            "candidate": self.candidate.to_json() if self.candidate else None,
            "confidence": round(self.confidence, 4),
            "margin": round(self.margin, 4),
            "reason": self.reason,
            "alternatives": [c.to_json() for c in self.alternatives],
        }


def decide(
    result: MatchResult,
    *,
    thresholds: DecisionThresholds,
    already_present: Optional[Set[str]] = None,
    roll_lengths: Optional[Iterable[int]] = None,
) -> DecisionResult:
    """Apply the safety policy to a :class:`MatchResult`."""
    already_present = already_present or set()
    best = result.best
    alternatives = result.candidates[1:4]

    if not result.normalized:
        return DecisionResult(
            Decision.EMPTY, None, 0.0, 0.0, [], "No characters could be extracted"
        )

    if best is None:
        return DecisionResult(
            Decision.NO_MATCH, None, 0.0, 0.0, [], "Roster is empty"
        )

    confidence = best.confidence
    margin = result.margin

    # --- 1. duplicate protection, checked before anything else ------------
    if best.roll_number in already_present and confidence >= thresholds.confirm_floor:
        return DecisionResult(
            Decision.ALREADY_PRESENT,
            best,
            confidence,
            margin,
            alternatives,
            f"{best.roll_number} is already marked present",
        )

    # --- 2. was the utterance a roll number at all? -----------------------
    # Two very different failures look alike if you only read ``confidence``:
    # a mumble that matches nothing, and a clean utterance that matches two
    # students equally well.  ``evidence`` (fit without the posterior)
    # separates them, so the second case gets a prompt instead of silence.
    top_two_mass = sum(c.confidence for c in result.candidates[:2])
    heard_something = (
        result.evidence >= thresholds.confirm_floor
        and top_two_mass >= thresholds.confirm_floor
    )

    if confidence < thresholds.confirm_floor and heard_something:
        runner_up = (
            result.candidates[1].roll_number
            if len(result.candidates) > 1
            else "another entry"
        )
        return DecisionResult(
            Decision.AMBIGUOUS,
            best,
            confidence,
            margin,
            alternatives,
            f"Too close to call between {best.roll_number} and {runner_up}",
        )

    if confidence < thresholds.confirm_floor:
        if not result.length_ok:
            expected = sorted({int(n) for n in (roll_lengths or [])})
            wanted = (
                " or ".join(str(n) for n in expected) if expected else "a roster length"
            )
            reason = (
                f"Heard {result.lattice_length} characters, expected {wanted}"
            )
            decision = Decision.INVALID_FORMAT
        elif result.unknown_tokens:
            reason = f"Unrecognised speech: {', '.join(result.unknown_tokens[:3])}"
            decision = Decision.NO_MATCH
        else:
            reason = "No roster entry matches closely enough"
            decision = Decision.NO_MATCH
        return DecisionResult(
            decision, best, confidence, margin, alternatives, reason
        )

    # --- 3. is one candidate clearly ahead of the rest? -------------------
    if margin < thresholds.min_margin and len(result.candidates) > 1:
        runner_up = result.candidates[1].roll_number
        return DecisionResult(
            Decision.AMBIGUOUS,
            best,
            confidence,
            margin,
            alternatives,
            f"Too close to call between {best.roll_number} and {runner_up}",
        )

    # --- 4. confident enough to act without a human? ----------------------
    if (
        thresholds.auto_confirm_enabled
        and confidence >= thresholds.auto_confirm
        and result.length_ok
        and not result.unknown_tokens
    ):
        return DecisionResult(
            Decision.AUTO_CONFIRMED,
            best,
            confidence,
            margin,
            alternatives,
            "High confidence, clear margin",
        )

    return DecisionResult(
        Decision.NEEDS_CONFIRMATION,
        best,
        confidence,
        margin,
        alternatives,
        "Confidence below the automatic threshold",
    )
