"""The recognition pipeline, end to end.

    transcript
        -> normalise into a character lattice
        -> apply the roster's positional prior
        -> score every roster entry (confusion-weighted)
        -> estimate confidence and margin
        -> apply the safety policy
        -> mark attendance, or ask the user

This service owns the orchestration only.  Every step it calls is independently
testable, which is what makes the synthetic evaluation in
``scripts/eval_matching.py`` meaningful.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Dict, List, Optional, Sequence

from app.config import Settings
from app.core.models import (
    CandidateModel,
    RecognitionResult,
    RecognitionSource,
)
from app.database.repo import AttendanceRepo, PersonalizationRepo
from app.matching.confusion import ConfusionModel
from app.matching.decision import Decision, DecisionResult, DecisionThresholds, decide
from app.matching.lattice import Lattice
from app.matching.matcher import Candidate, MatchResult, match
from app.matching.normalize import contains_cancel_word, normalize, normalize_manual
from app.matching.profile import RosterProfile
from app.services.roster_service import RosterService

log = logging.getLogger(__name__)


class RecognitionService:
    def __init__(
        self,
        *,
        settings: Settings,
        roster_service: RosterService,
        attendance_repo: AttendanceRepo,
        personalization_repo: PersonalizationRepo,
    ) -> None:
        self.settings = settings
        self.roster = roster_service
        self.attendance = attendance_repo
        self.personalization = personalization_repo
        self._profile_cache: Dict[int, RosterProfile] = {}

    # ------------------------------------------------------------- policy --
    def thresholds(self) -> DecisionThresholds:
        t = DecisionThresholds(
            auto_confirm=self.settings.auto_confirm_threshold,
            confirm_floor=self.settings.confirm_threshold,
            min_margin=self.settings.min_margin,
            auto_confirm_enabled=self.settings.auto_confirm_enabled,
        )
        t.validate()
        return t

    def confusion_model(self) -> ConfusionModel:
        """The personalised confusion model, or the seeded prior if disabled."""
        if not self.settings.personalization_enabled:
            return ConfusionModel()
        return ConfusionModel.from_counts(self.personalization.confusion_rows())

    def roster_profile(self, group_id: int, *, refresh: bool = False) -> RosterProfile:
        if refresh or group_id not in self._profile_cache:
            self._profile_cache[group_id] = self.roster.profile(group_id)
        return self._profile_cache[group_id]

    def roll_lengths(self, group_id: Optional[int]) -> set:
        """Identifier lengths this roster uses.

        Learned, never configured: a cohort with both 7- and 8-character roll
        numbers must accept both, and the only reliable source for that is the
        roster itself.
        """
        if group_id is None:
            return set()
        lengths = self.roster_profile(group_id).lengths
        if lengths:
            return lengths
        return {
            n
            for n in range(
                self.settings.roll_min_length, self.settings.roll_max_length + 1
            )
        }

    def invalidate_profile(self, group_id: Optional[int] = None) -> None:
        if group_id is None:
            self._profile_cache.clear()
        else:
            self._profile_cache.pop(group_id, None)

    # ---------------------------------------------------------- recognise --
    def build_lattice(self, transcript: str, group_id: Optional[int]) -> Lattice:
        lattice = normalize(transcript, roll_lengths=self.roll_lengths(group_id))
        if group_id is not None:
            lattice = self.roster_profile(group_id).constrain(lattice)
        return lattice

    def evaluate(
        self,
        transcript: str,
        *,
        group_id: int,
        already_present: Optional[set] = None,
        asr_confidence: float = 1.0,
    ) -> tuple[Lattice, MatchResult, DecisionResult]:
        """Run the pipeline without touching the database.

        Exposed separately so benchmarks and tests can measure the decision
        logic in isolation from attendance side effects.
        """
        lattice = self.build_lattice(transcript, group_id)
        students = self.roster.students(group_id)
        lengths = self.roll_lengths(group_id)
        result = match(
            lattice,
            students,
            model=self.confusion_model(),
            asr_confidence=asr_confidence,
            roll_lengths=lengths,
        )
        decision = decide(
            result,
            thresholds=self.thresholds(),
            already_present=already_present or set(),
            roll_lengths=lengths,
        )
        return lattice, result, decision

    def recognize(
        self,
        transcript: str,
        *,
        session_id: Optional[int],
        group_id: int,
        asr_confidence: float = 1.0,
        latency_ms: Optional[int] = None,
        asr_engine: Optional[str] = None,
        asr_model: Optional[str] = None,
        apply: bool = True,
        audio_path: Optional[str] = None,
    ) -> RecognitionResult:
        """Full pipeline including the attendance side effect."""
        started = time.perf_counter()

        if contains_cancel_word(transcript):
            return RecognitionResult(
                recognition_id=str(uuid.uuid4()),
                transcript=transcript,
                decision="empty",
                reason="Cancellation word heard -- nothing was marked",
                asr_engine=asr_engine,
                asr_model=asr_model,
            )

        present = (
            self.attendance.present_set(session_id) if session_id is not None else set()
        )
        lattice, result, decision = self.evaluate(
            transcript,
            group_id=group_id,
            already_present=present,
            asr_confidence=asr_confidence,
        )

        elapsed = latency_ms
        if elapsed is None:
            elapsed = int((time.perf_counter() - started) * 1000)

        out = RecognitionResult(
            recognition_id=str(uuid.uuid4()),
            transcript=transcript,
            normalized=result.normalized,
            decision=decision.decision.value,
            reason=decision.reason,
            confidence=decision.confidence,
            margin=decision.margin,
            evidence=result.evidence,
            candidate=_to_model(decision.candidate),
            alternatives=[_to_model(c) for c in decision.alternatives if c],
            already_present=decision.decision == Decision.ALREADY_PRESENT,
            lattice=lattice.to_json(),
            unknown_tokens=result.unknown_tokens,
            dropped_tokens=result.dropped_tokens,
            latency_ms=elapsed,
            asr_engine=asr_engine,
            asr_model=asr_model,
        )

        if (
            apply
            and session_id is not None
            and decision.marks_attendance
            and decision.candidate is not None
        ):
            self.attendance.append(
                session_id,
                decision.candidate.roll_number,
                "mark",
                source=RecognitionSource.VOICE.value,
                raw_transcript=transcript,
                normalized=result.normalized,
                confidence=decision.confidence,
                margin=decision.margin,
                decision=decision.decision.value,
                asr_engine=asr_engine,
                asr_model=asr_model,
                latency_ms=elapsed,
                user_confirmed=False,
                audio_path=audio_path,
                candidates=[c.to_json() for c in result.candidates[:3]],
            )
            out.marked = True

        return out

    # ------------------------------------------------- human-in-the-loop ---
    def confirm(
        self,
        *,
        session_id: int,
        roll_number: str,
        raw_transcript: Optional[str] = None,
        normalized: Optional[str] = None,
        confidence: Optional[float] = None,
        corrected_from: Optional[str] = None,
        latency_ms: Optional[int] = None,
        source: RecognitionSource = RecognitionSource.VOICE,
    ) -> Dict:
        """Mark a student after the user confirmed or corrected a suggestion."""
        roll = normalize_manual(roll_number)
        present = self.attendance.present_set(session_id)
        if roll in present:
            return {"marked": False, "already_present": True, "roll_number": roll}

        was_corrected = bool(corrected_from and corrected_from != roll)
        self.attendance.append(
            session_id,
            roll,
            "mark",
            source=source.value,
            raw_transcript=raw_transcript,
            normalized=normalized,
            confidence=confidence,
            decision="user_confirmed",
            latency_ms=latency_ms,
            user_confirmed=True,
            was_corrected=was_corrected,
            corrected_from=corrected_from,
        )

        # A correction is a labelled training example -- feed it back.
        #
        # The supervision signal is what the pipeline *heard* versus what the
        # user settled on, not which suggestion they clicked past.  Keying this
        # off ``corrected_from`` loses the most valuable case: the system
        # produced the right roll number but with too little confidence to act,
        # and the transcript still shows exactly which character it fumbled.
        heard = normalize_manual(normalized or "")
        if heard and heard != roll and self.settings.personalization_enabled:
            self.learn_correction(
                session_id=session_id,
                raw_transcript=raw_transcript,
                normalized=heard,
                corrected_to=roll,
                confidence=confidence,
            )

        return {"marked": True, "already_present": False, "roll_number": roll}

    def learn_correction(
        self,
        *,
        session_id: Optional[int],
        raw_transcript: Optional[str],
        normalized: str,
        corrected_to: str,
        confidence: Optional[float] = None,
    ) -> None:
        """Update the confusion model from a user correction.

        Only equal-length pairs teach the character model; unequal lengths are
        still recorded as corrections (useful for evaluation) but are not
        aligned, because a wrong alignment is worse than no alignment.
        """
        heard = normalize_manual(normalized)
        truth = normalize_manual(corrected_to)
        self.personalization.record_correction(
            session_id=session_id,
            raw_transcript=raw_transcript,
            normalized=heard,
            corrected_to=truth,
            confidence=confidence,
        )
        if len(heard) != len(truth) or not heard:
            return
        weight = self.settings.correction_weight
        for h, t in zip(heard, truth):
            if h != t:
                self.personalization.bump_confusion(t, h, weight)

    def undo_last(self, session_id: int) -> Optional[Dict]:
        """Append a compensating ``unmark`` for the most recent live mark."""
        last = self.attendance.last_mark(session_id)
        if last is None:
            return None
        self.attendance.append(
            session_id,
            last.roll_number,
            "unmark",
            source=RecognitionSource.UNDO.value,
            decision="undo",
            raw_transcript=last.raw_transcript,
        )
        return {"roll_number": last.roll_number, "undone_event_id": last.id}


def _to_model(candidate: Optional[Candidate]) -> Optional[CandidateModel]:
    if candidate is None:
        return None
    return CandidateModel(
        roll_number=candidate.roll_number,
        name=candidate.name,
        fit=candidate.fit,
        posterior=candidate.posterior,
        confidence=candidate.confidence,
        mismatches=candidate.mismatches,
    )
