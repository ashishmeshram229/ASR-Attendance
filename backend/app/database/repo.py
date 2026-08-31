"""Data access.

Attendance is an *append-only event log*.  ``present`` is never stored as a
column -- it is a projection over the events for a session.  Two consequences
matter in practice:

* ``UNDO LAST`` is exact.  It appends a compensating ``unmark`` event rather
  than trying to reconstruct a previous state.
* The provenance trail required by section 19 comes for free, because nothing
  is ever overwritten.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.core.models import (
    AttendanceEvent,
    AttendanceSession,
    AttendanceStatus,
    RecognitionSource,
    RosterGroup,
    RosterRow,
    Student,
)
from app.database.db import Database


class RosterRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    # -- groups ------------------------------------------------------------
    def create_group(self, name: str, *, replace: bool = False) -> int:
        with self.db.cursor() as cur:
            if replace:
                cur.execute("DELETE FROM roster_groups WHERE name = ?", (name,))
            cur.execute(
                "INSERT OR IGNORE INTO roster_groups (name) VALUES (?)", (name,)
            )
            cur.execute("SELECT id FROM roster_groups WHERE name = ?", (name,))
            return int(cur.fetchone()["id"])

    def list_groups(self) -> List[RosterGroup]:
        with self.db.read() as cur:
            cur.execute(
                """
                SELECT g.id, g.name, g.created_at,
                       SUM(CASE WHEN s.active = 1 THEN 1 ELSE 0 END) AS student_count
                FROM roster_groups g
                LEFT JOIN students s ON s.roster_group_id = g.id
                GROUP BY g.id
                ORDER BY g.created_at DESC, g.id DESC
                """
            )
            return [
                RosterGroup(
                    id=r["id"],
                    name=r["name"],
                    created_at=r["created_at"],
                    student_count=r["student_count"] or 0,
                )
                for r in cur.fetchall()
            ]

    def get_group(self, group_id: int) -> Optional[RosterGroup]:
        with self.db.read() as cur:
            cur.execute(
                "SELECT id, name, created_at FROM roster_groups WHERE id = ?",
                (group_id,),
            )
            row = cur.fetchone()
            if row is None:
                return None
            cur.execute(
                "SELECT COUNT(*) AS n FROM students WHERE roster_group_id = ? AND active = 1",
                (group_id,),
            )
            return RosterGroup(
                id=row["id"],
                name=row["name"],
                created_at=row["created_at"],
                student_count=cur.fetchone()["n"],
            )

    def delete_group(self, group_id: int) -> None:
        with self.db.cursor() as cur:
            cur.execute("DELETE FROM roster_groups WHERE id = ?", (group_id,))

    # -- students ----------------------------------------------------------
    def add_students(
        self, group_id: int, students: Iterable[Tuple[str, str]]
    ) -> Tuple[int, List[str]]:
        """Insert students, returning ``(inserted, duplicates)``."""
        inserted = 0
        duplicates: List[str] = []
        with self.db.cursor() as cur:
            for roll, name in students:
                cur.execute(
                    "SELECT 1 FROM students WHERE roster_group_id = ? AND roll_number = ?",
                    (group_id, roll),
                )
                if cur.fetchone():
                    duplicates.append(roll)
                    continue
                cur.execute(
                    "INSERT INTO students (roster_group_id, roll_number, name) VALUES (?, ?, ?)",
                    (group_id, roll, name),
                )
                inserted += 1
        return inserted, duplicates

    def list_students(self, group_id: int, *, active_only: bool = True) -> List[Student]:
        query = (
            "SELECT id, roll_number, name, active FROM students WHERE roster_group_id = ?"
        )
        if active_only:
            query += " AND active = 1"
        query += " ORDER BY roll_number"
        with self.db.read() as cur:
            cur.execute(query, (group_id,))
            return [
                Student(
                    id=r["id"],
                    roll_number=r["roll_number"],
                    name=r["name"],
                    active=bool(r["active"]),
                )
                for r in cur.fetchall()
            ]

    def update_student(self, student_id: int, **fields: Any) -> None:
        allowed = {"roll_number", "name", "active"}
        updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return
        assignments = ", ".join(f"{k} = ?" for k in updates)
        with self.db.cursor() as cur:
            cur.execute(
                f"UPDATE students SET {assignments} WHERE id = ?",
                (*updates.values(), student_id),
            )

    def delete_student(self, student_id: int) -> None:
        with self.db.cursor() as cur:
            cur.execute("DELETE FROM students WHERE id = ?", (student_id,))


class SessionRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    def create(self, name: str, roster_group_id: int, notes: str = "") -> int:
        with self.db.cursor() as cur:
            cur.execute(
                "INSERT INTO sessions (name, roster_group_id, notes) VALUES (?, ?, ?)",
                (name, roster_group_id, notes),
            )
            return int(cur.lastrowid)

    def get(self, session_id: int) -> Optional[AttendanceSession]:
        with self.db.read() as cur:
            cur.execute("SELECT * FROM sessions WHERE id = ?", (session_id,))
            row = cur.fetchone()
        return self._to_model(row) if row else None

    def list(self, limit: int = 50) -> List[AttendanceSession]:
        with self.db.read() as cur:
            cur.execute(
                "SELECT * FROM sessions ORDER BY started_at DESC, id DESC LIMIT ?",
                (limit,),
            )
            rows = cur.fetchall()
        return [self._to_model(r) for r in rows]

    def end(self, session_id: int) -> None:
        with self.db.cursor() as cur:
            cur.execute(
                "UPDATE sessions SET ended_at = datetime('now') WHERE id = ? AND ended_at IS NULL",
                (session_id,),
            )

    def delete(self, session_id: int) -> None:
        with self.db.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    @staticmethod
    def _to_model(row) -> AttendanceSession:
        return AttendanceSession(
            id=row["id"],
            name=row["name"],
            roster_group_id=row["roster_group_id"],
            started_at=row["started_at"],
            ended_at=row["ended_at"],
            notes=row["notes"],
        )


class AttendanceRepo:
    """Append-only attendance events plus the projections built from them."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def append(
        self,
        session_id: int,
        roll_number: str,
        action: str,
        *,
        source: str = RecognitionSource.VOICE.value,
        raw_transcript: Optional[str] = None,
        normalized: Optional[str] = None,
        confidence: Optional[float] = None,
        margin: Optional[float] = None,
        decision: Optional[str] = None,
        asr_engine: Optional[str] = None,
        asr_model: Optional[str] = None,
        latency_ms: Optional[int] = None,
        user_confirmed: bool = False,
        was_corrected: bool = False,
        corrected_from: Optional[str] = None,
        audio_path: Optional[str] = None,
        candidates: Optional[Sequence[Dict]] = None,
    ) -> int:
        with self.db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO attendance_events (
                    session_id, roll_number, action, source, raw_transcript,
                    normalized, confidence, margin, decision, asr_engine,
                    asr_model, latency_ms, user_confirmed, was_corrected,
                    corrected_from, audio_path, candidates_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    session_id,
                    roll_number,
                    action,
                    source,
                    raw_transcript,
                    normalized,
                    confidence,
                    margin,
                    decision,
                    asr_engine,
                    asr_model,
                    latency_ms,
                    int(user_confirmed),
                    int(was_corrected),
                    corrected_from,
                    audio_path,
                    json.dumps(list(candidates)) if candidates else None,
                ),
            )
            return int(cur.lastrowid)

    def present_set(self, session_id: int) -> Set[str]:
        """Roll numbers currently marked present, derived from the event log."""
        return {row.roll_number for row in self.projection(session_id).values()
                if row.status == AttendanceStatus.PRESENT}

    def projection(self, session_id: int) -> Dict[str, RosterRow]:
        """Fold the event log into a per-student current state."""
        state: Dict[str, RosterRow] = {}
        with self.db.read() as cur:
            cur.execute(
                """
                SELECT roll_number, action, created_at, source, confidence, was_corrected
                FROM attendance_events
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (session_id,),
            )
            for r in cur.fetchall():
                roll = r["roll_number"]
                if r["action"] == "mark":
                    state[roll] = RosterRow(
                        roll_number=roll,
                        status=AttendanceStatus.PRESENT,
                        marked_at=r["created_at"],
                        source=RecognitionSource(r["source"]),
                        confidence=r["confidence"],
                        was_corrected=bool(r["was_corrected"]),
                    )
                else:
                    state.pop(roll, None)
        return state

    def last_mark(self, session_id: int) -> Optional[AttendanceEvent]:
        """The most recent ``mark`` that has not since been undone."""
        present = self.present_set(session_id)
        if not present:
            return None
        with self.db.read() as cur:
            cur.execute(
                """
                SELECT * FROM attendance_events
                WHERE session_id = ? AND action = 'mark'
                ORDER BY id DESC
                """,
                (session_id,),
            )
            for row in cur.fetchall():
                if row["roll_number"] in present:
                    return self._to_event(row)
        return None

    def events(self, session_id: int, limit: int = 500) -> List[AttendanceEvent]:
        with self.db.read() as cur:
            cur.execute(
                "SELECT * FROM attendance_events WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            )
            return [self._to_event(r) for r in cur.fetchall()]

    def reset(self, session_id: int) -> int:
        """Unmark everyone.  Implemented as compensating events, not a DELETE."""
        present = self.present_set(session_id)
        for roll in sorted(present):
            self.append(
                session_id,
                roll,
                "unmark",
                source=RecognitionSource.BULK.value,
                decision="reset",
            )
        return len(present)

    def stats(self, session_id: int) -> Dict[str, Any]:
        with self.db.read() as cur:
            cur.execute(
                """
                SELECT AVG(confidence) AS mean_conf,
                       AVG(latency_ms)  AS mean_latency,
                       SUM(was_corrected) AS corrections
                FROM attendance_events
                WHERE session_id = ? AND action = 'mark'
                """,
                (session_id,),
            )
            row = cur.fetchone()
        return {
            "mean_confidence": row["mean_conf"],
            "mean_latency_ms": row["mean_latency"],
            "corrections": row["corrections"] or 0,
        }

    @staticmethod
    def _to_event(row) -> AttendanceEvent:
        return AttendanceEvent(
            id=row["id"],
            session_id=row["session_id"],
            roll_number=row["roll_number"],
            action=row["action"],
            created_at=row["created_at"],
            source=row["source"],
            raw_transcript=row["raw_transcript"],
            normalized=row["normalized"],
            confidence=row["confidence"],
            decision=row["decision"],
            latency_ms=row["latency_ms"],
            user_confirmed=bool(row["user_confirmed"]),
            was_corrected=bool(row["was_corrected"]),
            corrected_from=row["corrected_from"],
        )


class PersonalizationRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    def confusion_rows(self) -> List[Tuple[str, str, float]]:
        with self.db.read() as cur:
            cur.execute("SELECT true_char, heard_char, count FROM confusion_counts")
            return [(r["true_char"], r["heard_char"], r["count"]) for r in cur.fetchall()]

    def bump_confusion(self, true_char: str, heard_char: str, weight: float) -> None:
        with self.db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO confusion_counts (true_char, heard_char, count)
                VALUES (?, ?, ?)
                ON CONFLICT(true_char, heard_char)
                DO UPDATE SET count = count + excluded.count,
                              updated_at = datetime('now')
                """,
                (true_char, heard_char, weight),
            )

    def record_correction(
        self,
        *,
        session_id: Optional[int],
        raw_transcript: Optional[str],
        normalized: str,
        corrected_to: str,
        confidence: Optional[float],
    ) -> int:
        with self.db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO corrections
                    (session_id, raw_transcript, normalized, corrected_to, confidence)
                VALUES (?,?,?,?,?)
                """,
                (session_id, raw_transcript, normalized, corrected_to, confidence),
            )
            return int(cur.lastrowid)

    def corrections(self, limit: int = 500) -> List[Dict[str, Any]]:
        with self.db.read() as cur:
            cur.execute(
                "SELECT * FROM corrections ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    def clear(self) -> None:
        with self.db.cursor() as cur:
            cur.execute("DELETE FROM confusion_counts")
            cur.execute("DELETE FROM corrections")

    # -- calibration -------------------------------------------------------
    def add_calibration_sample(self, **fields: Any) -> int:
        cols = [
            "prompt_text", "prompt_kind", "transcript", "normalized",
            "audio_path", "duration_ms", "asr_engine", "asr_model",
        ]
        values = [fields.get(c) for c in cols]
        with self.db.cursor() as cur:
            cur.execute(
                f"INSERT INTO calibration_samples ({','.join(cols)}) "
                f"VALUES ({','.join('?' * len(cols))})",
                values,
            )
            return int(cur.lastrowid)

    def calibration_samples(self, limit: int = 1000) -> List[Dict[str, Any]]:
        with self.db.read() as cur:
            cur.execute(
                "SELECT * FROM calibration_samples ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    def clear_calibration(self) -> List[str]:
        """Delete calibration rows, returning any audio paths so the caller
        can remove the files too -- the privacy page promises this works."""
        with self.db.read() as cur:
            cur.execute(
                "SELECT audio_path FROM calibration_samples WHERE audio_path IS NOT NULL"
            )
            paths = [r["audio_path"] for r in cur.fetchall()]
        with self.db.cursor() as cur:
            cur.execute("DELETE FROM calibration_samples")
        return paths

    # -- benchmarks --------------------------------------------------------
    def save_benchmark(self, metrics: Dict[str, Any]) -> int:
        cols = [
            "label", "engine", "model", "personalized", "samples",
            "exact_accuracy", "character_accuracy", "auto_accept_rate",
            "auto_accept_accuracy", "false_accept_rate", "correction_rate",
            "mean_latency_ms", "p95_latency_ms", "details_json",
        ]
        values = [metrics.get(c) for c in cols]
        with self.db.cursor() as cur:
            cur.execute(
                f"INSERT INTO benchmark_runs ({','.join(cols)}) "
                f"VALUES ({','.join('?' * len(cols))})",
                values,
            )
            return int(cur.lastrowid)

    def benchmarks(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.db.read() as cur:
            cur.execute(
                "SELECT * FROM benchmark_runs ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in cur.fetchall()]


class SettingsRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    def all(self) -> Dict[str, Any]:
        with self.db.read() as cur:
            cur.execute("SELECT key, value FROM app_settings")
            out: Dict[str, Any] = {}
            for r in cur.fetchall():
                try:
                    out[r["key"]] = json.loads(r["value"])
                except json.JSONDecodeError:
                    out[r["key"]] = r["value"]
            return out

    def set_many(self, values: Dict[str, Any]) -> None:
        with self.db.cursor() as cur:
            for key, value in values.items():
                cur.execute(
                    """
                    INSERT INTO app_settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE
                        SET value = excluded.value, updated_at = datetime('now')
                    """,
                    (key, json.dumps(value)),
                )
