"""Session lifecycle and the roster-plus-attendance projection the UI renders."""

from __future__ import annotations

from typing import Dict, List, Optional

from app.core.models import (
    AttendanceSession,
    AttendanceStatus,
    RosterRow,
    SessionSummary,
)
from app.database.repo import AttendanceRepo, SessionRepo
from app.services.roster_service import RosterService


class SessionService:
    def __init__(
        self,
        *,
        session_repo: SessionRepo,
        attendance_repo: AttendanceRepo,
        roster_service: RosterService,
    ) -> None:
        self.sessions = session_repo
        self.attendance = attendance_repo
        self.roster = roster_service

    def create(self, name: str, roster_group_id: int, notes: str = "") -> AttendanceSession:
        session_id = self.sessions.create(name, roster_group_id, notes)
        return self.get(session_id)  # type: ignore[return-value]

    def get(self, session_id: int) -> Optional[AttendanceSession]:
        session = self.sessions.get(session_id)
        if session is None:
            return None
        rows = self.rows(session_id)
        session.total_count = len(rows)
        session.present_count = sum(
            1 for r in rows if r.status == AttendanceStatus.PRESENT
        )
        return session

    def list(self, limit: int = 50) -> List[AttendanceSession]:
        out: List[AttendanceSession] = []
        for session in self.sessions.list(limit):
            assert session.id is not None
            rows = self.rows(session.id)
            session.total_count = len(rows)
            session.present_count = sum(
                1 for r in rows if r.status == AttendanceStatus.PRESENT
            )
            out.append(session)
        return out

    def rows(self, session_id: int) -> List[RosterRow]:
        """The roster, annotated with the current attendance projection."""
        session = self.sessions.get(session_id)
        if session is None:
            return []
        students = self.roster.students(session.roster_group_id)
        marks: Dict[str, RosterRow] = self.attendance.projection(session_id)

        rows: List[RosterRow] = []
        for student in students:
            mark = marks.get(student.roll_number)
            if mark is not None:
                rows.append(
                    RosterRow(
                        roll_number=student.roll_number,
                        name=student.name,
                        status=AttendanceStatus.PRESENT,
                        marked_at=mark.marked_at,
                        source=mark.source,
                        confidence=mark.confidence,
                        was_corrected=mark.was_corrected,
                    )
                )
            else:
                rows.append(
                    RosterRow(
                        roll_number=student.roll_number,
                        name=student.name,
                        status=AttendanceStatus.ABSENT,
                    )
                )
        return rows

    def summary(self, session_id: int) -> Optional[SessionSummary]:
        session = self.get(session_id)
        if session is None:
            return None
        rows = self.rows(session_id)
        stats = self.attendance.stats(session_id)
        present = sum(1 for r in rows if r.status == AttendanceStatus.PRESENT)
        return SessionSummary(
            session=session,
            rows=rows,
            present=present,
            absent=len(rows) - present,
            total=len(rows),
            corrections=stats["corrections"],
            mean_confidence=stats["mean_confidence"],
            mean_latency_ms=stats["mean_latency_ms"],
        )

    def end(self, session_id: int) -> None:
        self.sessions.end(session_id)

    def reset(self, session_id: int) -> int:
        return self.attendance.reset(session_id)

    def delete(self, session_id: int) -> None:
        self.sessions.delete(session_id)
