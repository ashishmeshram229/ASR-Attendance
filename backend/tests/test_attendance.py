"""Attendance semantics: marking, duplicates, undo, reset and provenance."""

from __future__ import annotations

from app.api.deps import AppContext
from app.core.models import AttendanceStatus, RecognitionSource


def test_mark_appears_in_projection(ctx: AppContext, session: int) -> None:
    ctx.attendance_repo.append(session, "DA26M004", "mark", confidence=0.97)
    rows = {r.roll_number: r for r in ctx.session_service.rows(session)}
    assert rows["DA26M004"].status == AttendanceStatus.PRESENT
    assert rows["DA26M005"].status == AttendanceStatus.ABSENT


def test_duplicate_marks_do_not_double_count(ctx: AppContext, session: int) -> None:
    for _ in range(3):
        ctx.recognition_service.confirm(session_id=session, roll_number="DA26M004")
    summary = ctx.session_service.summary(session)
    assert summary.present == 1


def test_confirm_reports_already_present(ctx: AppContext, session: int) -> None:
    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M004")
    second = ctx.recognition_service.confirm(session_id=session, roll_number="DA26M004")
    assert second["already_present"] is True
    assert second["marked"] is False


def test_undo_removes_only_the_last_mark(ctx: AppContext, session: int) -> None:
    for roll in ("DA26M001", "DA26M002", "DA26M003"):
        ctx.recognition_service.confirm(session_id=session, roll_number=roll)

    undone = ctx.recognition_service.undo_last(session)
    assert undone["roll_number"] == "DA26M003"

    present = ctx.attendance_repo.present_set(session)
    assert present == {"DA26M001", "DA26M002"}


def test_undo_on_empty_session_is_a_no_op(ctx: AppContext, session: int) -> None:
    assert ctx.recognition_service.undo_last(session) is None


def test_undo_then_remark_works(ctx: AppContext, session: int) -> None:
    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M001")
    ctx.recognition_service.undo_last(session)
    result = ctx.recognition_service.confirm(session_id=session, roll_number="DA26M001")
    assert result["marked"] is True
    assert ctx.attendance_repo.present_set(session) == {"DA26M001"}


def test_undo_skips_already_undone_marks(ctx: AppContext, session: int) -> None:
    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M001")
    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M002")
    ctx.recognition_service.undo_last(session)  # removes 002
    ctx.recognition_service.undo_last(session)  # must remove 001, not 002 again
    assert ctx.attendance_repo.present_set(session) == set()


def test_reset_clears_everyone(ctx: AppContext, session: int) -> None:
    for roll in ("DA26M001", "DA26M002"):
        ctx.recognition_service.confirm(session_id=session, roll_number=roll)
    cleared = ctx.session_service.reset(session)
    assert cleared == 2
    assert ctx.attendance_repo.present_set(session) == set()


def test_event_log_is_append_only(ctx: AppContext, session: int) -> None:
    """Undo must not delete history -- the audit trail is the point."""
    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M001")
    ctx.recognition_service.undo_last(session)
    events = ctx.attendance_repo.events(session)
    assert len(events) == 2
    assert {e.action for e in events} == {"mark", "unmark"}


def test_provenance_is_recorded(ctx: AppContext, session: int) -> None:
    ctx.recognition_service.confirm(
        session_id=session,
        roll_number="DA26M004",
        raw_transcript="D A two six M oh oh four",
        normalized="DA26MOO4",
        confidence=0.88,
        corrected_from="DA26M001",
    )
    event = ctx.attendance_repo.events(session)[0]
    assert event.raw_transcript == "D A two six M oh oh four"
    assert event.normalized == "DA26MOO4"
    assert event.confidence == 0.88
    assert event.user_confirmed is True
    assert event.was_corrected is True
    assert event.corrected_from == "DA26M001"


def test_correction_feeds_the_confusion_model(ctx: AppContext, session: int) -> None:
    before = ctx.recognition_service.confusion_model().score("0", "Q")
    for _ in range(10):
        ctx.recognition_service.learn_correction(
            session_id=session,
            raw_transcript=None,
            normalized="DA26MQ04",
            corrected_to="DA26M004",
        )
    after = ctx.recognition_service.confusion_model().score("0", "Q")
    assert after > before


def test_correction_of_different_length_is_logged_but_not_aligned(
    ctx: AppContext, session: int
) -> None:
    ctx.recognition_service.learn_correction(
        session_id=session,
        raw_transcript=None,
        normalized="DA26M04",
        corrected_to="DA26M004",
    )
    assert len(ctx.personalization_repo.corrections()) == 1
    assert ctx.personalization_repo.confusion_rows() == []


def test_manual_source_is_distinguishable(ctx: AppContext, session: int) -> None:
    ctx.recognition_service.confirm(
        session_id=session, roll_number="DA26M004",
        source=RecognitionSource.MANUAL,
    )
    rows = {r.roll_number: r for r in ctx.session_service.rows(session)}
    assert rows["DA26M004"].source == RecognitionSource.MANUAL
