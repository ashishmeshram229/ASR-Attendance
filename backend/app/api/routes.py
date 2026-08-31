"""REST endpoints.

Grouped into one module by resource rather than split across many files: the
surface is small enough that one readable file beats six files of imports.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app.api.deps import get_context
from app.asr.registry import EngineManager
from app.core.models import (
    AttendanceEvent,
    AttendanceSession,
    ConfirmRequest,
    ManualMarkRequest,
    RecognitionRequest,
    RecognitionResult,
    RecognitionSource,
    RosterGroup,
    RosterImportResult,
    RosterRow,
    SessionCreate,
    SessionSummary,
    SettingsPatch,
    Student,
    StudentCreate,
    StudentUpdate,
)
from app.services import export_service

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")


# ============================================================== system =======
@router.get("/health")
def health() -> dict:
    ctx = get_context()
    return {
        "status": "ok",
        "offline": True,
        "asr": ctx.engines.status(),
        "database": str(ctx.settings.db_path),
        "roll_min_length": ctx.settings.roll_min_length,
        "roll_max_length": ctx.settings.roll_max_length,
    }


@router.get("/system/info")
def system_info() -> dict:
    ctx = get_context()
    return {
        "platform": ctx.platform.to_json(),
        "asr": ctx.engines.status(),
        "models": EngineManager.model_options(),
        "settings": _settings_payload(),
        "privacy": {
            "store_raw_audio": ctx.settings.store_raw_audio,
            "audio_dir": str(ctx.settings.audio_dir),
            "calibration_dir": str(ctx.settings.calibration_dir),
            "database": str(ctx.settings.db_path),
            "network_calls": "none after model download",
        },
    }


@router.get("/settings")
def read_settings() -> dict:
    return _settings_payload()


@router.patch("/settings")
def patch_settings(patch: SettingsPatch) -> dict:
    ctx = get_context()
    applied = ctx.update_settings(patch.model_dump(exclude_none=True))
    return {"applied": applied, "settings": _settings_payload()}


@router.post("/asr/load")
def load_engine(engine: Optional[str] = None) -> dict:
    ctx = get_context()
    ok = ctx.engines.reload(engine) if engine else ctx.engines.ensure_loaded()
    return {"ok": ok, "asr": ctx.engines.status()}


def _settings_payload() -> dict:
    s = get_context().settings
    return {
        "auto_confirm_threshold": s.auto_confirm_threshold,
        "confirm_threshold": s.confirm_threshold,
        "min_margin": s.min_margin,
        "auto_confirm_enabled": s.auto_confirm_enabled,
        "silence_timeout_ms": s.silence_timeout_ms,
        "min_utterance_ms": s.min_utterance_ms,
        "max_utterance_ms": s.max_utterance_ms,
        "vad_threshold_db": s.vad_threshold_db,
        "vad_sensitivity": s.vad_sensitivity,
        "partial_results": s.partial_results,
        "store_raw_audio": s.store_raw_audio,
        "personalization_enabled": s.personalization_enabled,
        "asr_model_size": s.asr_model_size,
        "asr_engine": s.asr_engine,
        "roll_min_length": s.roll_min_length,
        "roll_max_length": s.roll_max_length,
    }


# =============================================================== roster ======
@router.get("/roster/groups", response_model=List[RosterGroup])
def list_groups() -> List[RosterGroup]:
    return get_context().roster_service.groups()


@router.post("/roster/import", response_model=RosterImportResult)
async def import_roster(
    file: UploadFile = File(...),
    name: Optional[str] = Query(None),
    replace: bool = Query(False),
) -> RosterImportResult:
    ctx = get_context()
    data = await file.read()
    group_name = name or (file.filename or "Roster").rsplit(".", 1)[0]
    result = ctx.roster_service.import_bytes(
        data, file.filename or "roster.csv", group_name, replace=replace
    )
    ctx.recognition_service.invalidate_profile()
    return result


@router.get("/roster/{group_id}/students", response_model=List[Student])
def list_students(group_id: int) -> List[Student]:
    return get_context().roster_service.students(group_id)


@router.get("/roster/{group_id}/profile")
def roster_profile(group_id: int) -> dict:
    ctx = get_context()
    profile = ctx.roster_service.profile(group_id)
    return profile.describe()


@router.post("/roster/{group_id}/students", response_model=Student)
def add_student(group_id: int, payload: StudentCreate) -> Student:
    ctx = get_context()
    ok, error = ctx.roster_service.add_student(
        group_id, payload.roll_number, payload.name
    )
    if not ok:
        raise HTTPException(status_code=400, detail=error or "Could not add student")
    ctx.recognition_service.invalidate_profile(group_id)
    for student in ctx.roster_service.students(group_id):
        if student.roll_number == payload.roll_number.upper():
            return student
    raise HTTPException(status_code=500, detail="Student was not persisted")


@router.patch("/roster/students/{student_id}")
def update_student(student_id: int, payload: StudentUpdate) -> dict:
    ctx = get_context()
    ctx.roster_repo.update_student(student_id, **payload.model_dump(exclude_none=True))
    ctx.recognition_service.invalidate_profile()
    return {"ok": True}


@router.delete("/roster/students/{student_id}")
def delete_student(student_id: int) -> dict:
    ctx = get_context()
    ctx.roster_repo.delete_student(student_id)
    ctx.recognition_service.invalidate_profile()
    return {"ok": True}


@router.delete("/roster/groups/{group_id}")
def delete_group(group_id: int) -> dict:
    ctx = get_context()
    ctx.roster_repo.delete_group(group_id)
    ctx.recognition_service.invalidate_profile(group_id)
    return {"ok": True}


# ============================================================= sessions ======
@router.get("/sessions", response_model=List[AttendanceSession])
def list_sessions(limit: int = 50) -> List[AttendanceSession]:
    return get_context().session_service.list(limit)


@router.post("/sessions", response_model=AttendanceSession)
def create_session(payload: SessionCreate) -> AttendanceSession:
    ctx = get_context()
    if ctx.roster_repo.get_group(payload.roster_group_id) is None:
        raise HTTPException(status_code=404, detail="Roster not found")
    return ctx.session_service.create(
        payload.name, payload.roster_group_id, payload.notes
    )


@router.get("/sessions/{session_id}", response_model=SessionSummary)
def get_session(session_id: int) -> SessionSummary:
    summary = get_context().session_service.summary(session_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return summary


@router.get("/sessions/{session_id}/rows", response_model=List[RosterRow])
def session_rows(session_id: int) -> List[RosterRow]:
    return get_context().session_service.rows(session_id)


@router.get("/sessions/{session_id}/events", response_model=List[AttendanceEvent])
def session_events(session_id: int, limit: int = 200) -> List[AttendanceEvent]:
    return get_context().attendance_repo.events(session_id, limit)


@router.post("/sessions/{session_id}/end")
def end_session(session_id: int) -> dict:
    get_context().session_service.end(session_id)
    return {"ok": True}


@router.post("/sessions/{session_id}/reset")
def reset_session(session_id: int) -> dict:
    cleared = get_context().session_service.reset(session_id)
    return {"ok": True, "cleared": cleared}


@router.delete("/sessions/{session_id}")
def delete_session(session_id: int) -> dict:
    get_context().session_service.delete(session_id)
    return {"ok": True}


# ========================================================== recognition ======
@router.post("/recognize/text", response_model=RecognitionResult)
def recognize_text(payload: RecognitionRequest) -> RecognitionResult:
    """Run the pipeline on a transcript produced elsewhere.

    This is the seam the automated tests, the benchmark harness and the
    "reprocess" button all use.
    """
    ctx = get_context()
    group_id = (
        ctx.group_for_session(payload.session_id)
        if payload.session_id is not None
        else None
    )
    if group_id is None:
        groups = ctx.roster_service.groups()
        if not groups:
            raise HTTPException(status_code=400, detail="No roster has been imported")
        group_id = groups[0].id  # type: ignore[assignment]

    return ctx.recognition_service.recognize(
        payload.transcript,
        session_id=payload.session_id,
        group_id=group_id,  # type: ignore[arg-type]
        asr_confidence=payload.asr_confidence,
        latency_ms=payload.latency_ms,
        apply=payload.apply,
    )


@router.post("/attendance/confirm")
def confirm(payload: ConfirmRequest) -> dict:
    ctx = get_context()
    return ctx.recognition_service.confirm(
        session_id=payload.session_id,
        roll_number=payload.roll_number,
        raw_transcript=payload.raw_transcript,
        normalized=payload.normalized,
        confidence=payload.confidence,
        corrected_from=payload.corrected_from,
        latency_ms=payload.latency_ms,
    )


@router.post("/attendance/manual")
def manual_mark(payload: ManualMarkRequest) -> dict:
    ctx = get_context()
    group_id = ctx.group_for_session(payload.session_id)
    if group_id is None:
        raise HTTPException(status_code=404, detail="Session not found")

    roll = payload.roll_number.strip().upper()
    known = {s.roll_number for s in ctx.roster_service.students(group_id)}
    if roll not in known:
        raise HTTPException(
            status_code=400, detail=f"{roll} is not on this roster"
        )
    return ctx.recognition_service.confirm(
        session_id=payload.session_id,
        roll_number=roll,
        raw_transcript=payload.raw_transcript,
        corrected_from=payload.corrected_from,
        source=RecognitionSource.MANUAL,
    )


@router.post("/attendance/undo")
def undo(session_id: int) -> dict:
    result = get_context().recognition_service.undo_last(session_id)
    if result is None:
        return {"ok": False, "reason": "Nothing to undo"}
    return {"ok": True, **result}


@router.post("/attendance/unmark")
def unmark(session_id: int, roll_number: str) -> dict:
    ctx = get_context()
    roll = roll_number.strip().upper()
    if roll not in ctx.attendance_repo.present_set(session_id):
        return {"ok": False, "reason": f"{roll} is not marked present"}
    ctx.attendance_repo.append(
        session_id, roll, "unmark", source=RecognitionSource.MANUAL.value,
        decision="manual_unmark",
    )
    return {"ok": True, "roll_number": roll}


# =============================================================== export ======
@router.get("/sessions/{session_id}/export")
def export_session(session_id: int, fmt: str = Query("csv", pattern="^(csv|xlsx)$")):
    ctx = get_context()
    summary = ctx.session_service.summary(session_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Session not found")

    if fmt == "xlsx":
        payload, media_type = export_service.to_xlsx(summary)
        extension = "xlsx" if media_type.endswith("sheet") else "csv"
    else:
        payload, media_type, extension = export_service.to_csv(summary), "text/csv", "csv"

    filename = export_service.filename_for(summary, extension)
    return Response(
        content=payload,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ====================================================== personalisation ======
@router.get("/personalization/status")
def personalization_status() -> dict:
    ctx = get_context()
    model = ctx.recognition_service.confusion_model()
    corrections = ctx.personalization_repo.corrections(limit=200)
    samples = ctx.personalization_repo.calibration_samples(limit=1000)
    return {
        "enabled": ctx.settings.personalization_enabled,
        "corrections": len(corrections),
        "calibration_samples": len(samples),
        "learned_confusions": model.top_confusions(20),
    }


@router.delete("/personalization")
def clear_personalization() -> dict:
    ctx = get_context()
    ctx.personalization_repo.clear()
    return {"ok": True}


@router.get("/benchmarks")
def list_benchmarks(limit: int = 20) -> List[dict]:
    return get_context().personalization_repo.benchmarks(limit)
