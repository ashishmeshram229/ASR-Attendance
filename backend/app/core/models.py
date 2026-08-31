"""Domain models shared by the services, the API and the tests."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

from app.matching.normalize import normalize_manual


class AttendanceStatus(str, Enum):
    PRESENT = "present"
    ABSENT = "absent"


class RecognitionSource(str, Enum):
    VOICE = "voice"
    MANUAL = "manual"
    IMPORT = "import"
    UNDO = "undo"
    BULK = "bulk"


# ------------------------------------------------------------------ roster --
class Student(BaseModel):
    id: Optional[int] = None
    roll_number: str
    name: str = ""
    active: bool = True

    @field_validator("roll_number")
    @classmethod
    def _clean_roll(cls, value: str) -> str:
        return normalize_manual(value)


class StudentCreate(BaseModel):
    roll_number: str
    name: str = ""


class StudentUpdate(BaseModel):
    roll_number: Optional[str] = None
    name: Optional[str] = None
    active: Optional[bool] = None


class RosterGroup(BaseModel):
    id: Optional[int] = None
    name: str
    student_count: int = 0
    created_at: Optional[str] = None


class RosterImportError(BaseModel):
    line: int
    value: str
    reason: str


class RosterImportResult(BaseModel):
    """Everything the import UI needs to explain what happened."""

    roster_group_id: Optional[int] = None
    group_name: str = ""
    imported: int = 0
    skipped: int = 0
    errors: List[RosterImportError] = Field(default_factory=list)
    duplicates: List[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.imported > 0 and not self.errors


# ---------------------------------------------------------------- sessions --
class SessionCreate(BaseModel):
    name: str
    roster_group_id: int
    notes: str = ""


class AttendanceSession(BaseModel):
    id: Optional[int] = None
    name: str
    roster_group_id: int
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    notes: str = ""
    present_count: int = 0
    total_count: int = 0


class RosterRow(BaseModel):
    """A roster entry projected against the current session's event log."""

    roll_number: str
    name: str = ""
    status: AttendanceStatus = AttendanceStatus.ABSENT
    marked_at: Optional[str] = None
    source: Optional[RecognitionSource] = None
    confidence: Optional[float] = None
    was_corrected: bool = False


# ------------------------------------------------------------- recognition --
class CandidateModel(BaseModel):
    roll_number: str
    name: Optional[str] = None
    fit: float = 0.0
    posterior: float = 0.0
    confidence: float = 0.0
    mismatches: List[int] = Field(default_factory=list)


class RecognitionRequest(BaseModel):
    """Recognise a transcript that was produced elsewhere (tests, replay, API)."""

    transcript: str
    session_id: Optional[int] = None
    asr_confidence: float = 1.0
    latency_ms: Optional[int] = None
    apply: bool = True


class ManualMarkRequest(BaseModel):
    roll_number: str
    session_id: int
    corrected_from: Optional[str] = None
    raw_transcript: Optional[str] = None


class ConfirmRequest(BaseModel):
    session_id: int
    roll_number: str
    recognition_id: Optional[str] = None
    raw_transcript: Optional[str] = None
    normalized: Optional[str] = None
    confidence: Optional[float] = None
    corrected_from: Optional[str] = None
    latency_ms: Optional[int] = None


class RecognitionResult(BaseModel):
    """The full recognition record -- also the WebSocket event payload."""

    recognition_id: str
    transcript: str = ""
    normalized: str = ""
    decision: str = "empty"
    reason: str = ""
    confidence: float = 0.0
    margin: float = 0.0
    evidence: float = 0.0
    candidate: Optional[CandidateModel] = None
    alternatives: List[CandidateModel] = Field(default_factory=list)
    marked: bool = False
    already_present: bool = False
    lattice: List[Dict[str, float]] = Field(default_factory=list)
    unknown_tokens: List[str] = Field(default_factory=list)
    dropped_tokens: List[str] = Field(default_factory=list)
    latency_ms: Optional[int] = None
    asr_engine: Optional[str] = None
    asr_model: Optional[str] = None
    partial: bool = False
    created_at: datetime = Field(default_factory=datetime.now)


class AttendanceEvent(BaseModel):
    id: int
    session_id: int
    roll_number: str
    action: str
    created_at: str
    source: str
    raw_transcript: Optional[str] = None
    normalized: Optional[str] = None
    confidence: Optional[float] = None
    decision: Optional[str] = None
    latency_ms: Optional[int] = None
    user_confirmed: bool = False
    was_corrected: bool = False
    corrected_from: Optional[str] = None


class SessionSummary(BaseModel):
    session: AttendanceSession
    rows: List[RosterRow]
    present: int
    absent: int
    total: int
    corrections: int = 0
    mean_confidence: Optional[float] = None
    mean_latency_ms: Optional[float] = None


# ------------------------------------------------------------- calibration --
class CalibrationPrompt(BaseModel):
    kind: str
    text: str
    index: int
    total: int


class CalibrationSample(BaseModel):
    id: Optional[int] = None
    prompt_text: str
    prompt_kind: str
    transcript: Optional[str] = None
    normalized: Optional[str] = None
    duration_ms: Optional[int] = None
    created_at: Optional[str] = None

    @property
    def correct(self) -> bool:
        return (self.normalized or "") == normalize_manual(self.prompt_text)


class EvaluationMetrics(BaseModel):
    """Attendance-specific metrics.  Word error rate is deliberately absent."""

    label: str
    samples: int = 0
    exact_accuracy: float = 0.0
    character_accuracy: float = 0.0
    auto_accept_rate: float = 0.0
    auto_accept_accuracy: float = 0.0
    false_accept_rate: float = 0.0
    correction_rate: float = 0.0
    mean_latency_ms: Optional[float] = None
    p95_latency_ms: Optional[float] = None
    details: Dict[str, Any] = Field(default_factory=dict)


class SettingsPatch(BaseModel):
    """User-editable subset of :class:`app.config.Settings`."""

    auto_confirm_threshold: Optional[float] = None
    confirm_threshold: Optional[float] = None
    min_margin: Optional[float] = None
    auto_confirm_enabled: Optional[bool] = None
    silence_timeout_ms: Optional[int] = None
    min_utterance_ms: Optional[int] = None
    max_utterance_ms: Optional[int] = None
    vad_threshold_db: Optional[float] = None
    vad_sensitivity: Optional[float] = None
    partial_results: Optional[bool] = None
    store_raw_audio: Optional[bool] = None
    personalization_enabled: Optional[bool] = None
    asr_model_size: Optional[str] = None
    asr_engine: Optional[str] = None
    roll_min_length: Optional[int] = None
    roll_max_length: Optional[int] = None
