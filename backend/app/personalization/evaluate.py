"""Attendance-specific evaluation metrics.

Word error rate is deliberately absent.  For this task it is close to
meaningless: a transcript can have a terrible WER and still yield the right
student, and a transcript with excellent WER can still mark the wrong one.

The metrics that matter here are:

``exact_accuracy``
    Fraction of utterances whose top candidate is the correct student.  This is
    the headline number.

``character_accuracy``
    Positional agreement between the normalised string and the truth.  Useful
    for diagnosing *where* the pipeline is losing information.

``auto_accept_rate`` / ``auto_accept_accuracy``
    How often the system acts without asking, and how often it is right when it
    does.  These are reported separately because a system that auto-confirms
    confidently and wrongly is far more dangerous than one that asks too often.

``false_accept_rate``
    Fraction of *all* utterances that were auto-confirmed as the wrong student.
    This is the number to minimise.  Section 32 makes it the primary safety
    constraint, and it is the one metric where a regression should block a
    release.
"""

from __future__ import annotations

import statistics
from typing import Dict, List, Optional, Sequence, Tuple

from app.core.models import EvaluationMetrics
from app.matching.confusion import ConfusionModel
from app.matching.decision import Decision, DecisionThresholds, decide
from app.matching.matcher import match
from app.matching.normalize import normalize
from app.matching.profile import RosterProfile


def _roll_of(entry) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return str(entry.get("roll_number", ""))
    return str(getattr(entry, "roll_number", ""))


def character_accuracy(predicted: str, truth: str) -> float:
    """Positional agreement, penalising length mismatch."""
    if not truth:
        return 0.0
    matches = sum(1 for p, t in zip(predicted, truth) if p == t)
    return matches / max(len(truth), len(predicted))


def evaluate_transcripts(
    cases: Sequence[Tuple[str, str]],
    roster: Sequence,
    profile: Optional[RosterProfile],
    model: ConfusionModel,
    settings,
    *,
    label: str = "run",
    latencies_ms: Optional[Sequence[float]] = None,
) -> EvaluationMetrics:
    """Score ``(transcript, expected_roll)`` pairs through the full pipeline."""
    thresholds = DecisionThresholds(
        auto_confirm=settings.auto_confirm_threshold,
        confirm_floor=settings.confirm_threshold,
        min_margin=settings.min_margin,
        auto_confirm_enabled=settings.auto_confirm_enabled,
    )

    # Lengths come from the roster or the profile -- never from a setting.
    lengths = set(profile.lengths) if profile is not None else set()
    if not lengths:
        lengths = {len(_roll_of(entry)) for entry in roster}

    total = len(cases)
    if total == 0:
        return EvaluationMetrics(label=label)

    exact = 0
    char_scores: List[float] = []
    auto_accepted = 0
    auto_correct = 0
    false_accepts = 0
    needs_user = 0
    rejected = 0
    per_decision: Dict[str, int] = {}
    failures: List[Dict] = []

    for transcript, truth in cases:
        lattice = normalize(transcript, roll_lengths=lengths)
        if profile is not None:
            lattice = profile.constrain(lattice)
        result = match(lattice, roster, model=model, roll_lengths=lengths)
        decision = decide(result, thresholds=thresholds, roll_lengths=lengths)

        predicted = decision.candidate.roll_number if decision.candidate else ""
        correct = predicted == truth

        if correct:
            exact += 1
        char_scores.append(character_accuracy(result.normalized, truth))

        key = decision.decision.value
        per_decision[key] = per_decision.get(key, 0) + 1

        if decision.decision == Decision.AUTO_CONFIRMED:
            auto_accepted += 1
            if correct:
                auto_correct += 1
            else:
                false_accepts += 1
                failures.append(
                    {
                        "transcript": transcript,
                        "expected": truth,
                        "predicted": predicted,
                        "confidence": round(decision.confidence, 3),
                        "severity": "false_accept",
                    }
                )
        elif decision.requires_user:
            needs_user += 1
            if not correct:
                failures.append(
                    {
                        "transcript": transcript,
                        "expected": truth,
                        "predicted": predicted,
                        "confidence": round(decision.confidence, 3),
                        "severity": "wrong_suggestion",
                    }
                )
        else:
            rejected += 1
            failures.append(
                {
                    "transcript": transcript,
                    "expected": truth,
                    "predicted": predicted,
                    "confidence": round(decision.confidence, 3),
                    "severity": "rejected",
                }
            )

    metrics = EvaluationMetrics(
        label=label,
        samples=total,
        exact_accuracy=exact / total,
        character_accuracy=statistics.fmean(char_scores) if char_scores else 0.0,
        auto_accept_rate=auto_accepted / total,
        auto_accept_accuracy=(auto_correct / auto_accepted) if auto_accepted else 0.0,
        false_accept_rate=false_accepts / total,
        correction_rate=needs_user / total,
        details={
            "decisions": per_decision,
            "rejected": rejected,
            "needs_user": needs_user,
            "false_accepts": false_accepts,
            "failures": failures[:25],
        },
    )

    if latencies_ms:
        ordered = sorted(latencies_ms)
        metrics.mean_latency_ms = statistics.fmean(ordered)
        idx = max(0, int(len(ordered) * 0.95) - 1)
        metrics.p95_latency_ms = ordered[idx]

    return metrics


def compare(base: EvaluationMetrics, personalized: EvaluationMetrics) -> Dict:
    """Honest delta report -- including when personalisation makes things worse."""
    delta_exact = personalized.exact_accuracy - base.exact_accuracy
    delta_false = personalized.false_accept_rate - base.false_accept_rate

    if delta_exact > 0.01 and delta_false <= 0.0:
        verdict = "Personalisation improves accuracy without adding false accepts"
    elif delta_exact > 0.01:
        verdict = (
            "Personalisation improves accuracy but raises the false-accept rate; "
            "consider a higher auto-confirm threshold"
        )
    elif abs(delta_exact) <= 0.01:
        verdict = "No measurable difference on this sample"
    else:
        verdict = "Personalisation performs worse here; keep the base model"

    return {
        "delta_exact_accuracy": round(delta_exact, 4),
        "delta_false_accept_rate": round(delta_false, 4),
        "delta_correction_rate": round(
            personalized.correction_rate - base.correction_rate, 4
        ),
        "verdict": verdict,
        "sample_size": base.samples,
        "caveat": (
            "Differences below roughly 2 percentage points are not meaningful "
            f"on {base.samples} samples."
        ),
    }
