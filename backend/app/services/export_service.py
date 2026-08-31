"""Attendance export to CSV and XLSX.

XLSX generation uses ``openpyxl`` when it is available and falls back to CSV
otherwise, so a missing optional wheel degrades the export rather than
breaking the application.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import List, Optional, Sequence, Tuple

from app.core.models import AttendanceStatus, SessionSummary

CSV_HEADERS = ["roll_number", "name", "status", "timestamp", "source", "confidence"]


def _format_time(value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value).strftime("%H:%M:%S")
    except ValueError:
        return value


def _rows(summary: SessionSummary) -> List[List[str]]:
    out: List[List[str]] = []
    for row in summary.rows:
        present = row.status == AttendanceStatus.PRESENT
        out.append(
            [
                row.roll_number,
                row.name,
                "Present" if present else "Absent",
                _format_time(row.marked_at) if present else "",
                (row.source.value if row.source else "") if present else "",
                f"{row.confidence:.2f}" if present and row.confidence is not None else "",
            ]
        )
    return out


def to_csv(summary: SessionSummary) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    writer.writerows(_rows(summary))
    return buffer.getvalue().encode("utf-8")


def to_xlsx(summary: SessionSummary) -> Tuple[bytes, str]:
    """Return ``(payload, media_type)``.  Falls back to CSV if openpyxl is absent."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:  # pragma: no cover - exercised only without openpyxl
        return to_csv(summary), "text/csv"

    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance"

    session = summary.session
    ws.append([session.name])
    ws.append([f"Date: {(session.started_at or '')[:10]}"])
    ws.append([f"Present: {summary.present} of {summary.total}"])
    ws.append([])
    ws["A1"].font = Font(size=14, bold=True)

    header_row = ws.max_row + 1
    ws.append([h.replace("_", " ").title() for h in CSV_HEADERS])
    header_fill = PatternFill("solid", fgColor="1F2937")
    for col in range(1, len(CSV_HEADERS) + 1):
        cell = ws.cell(row=header_row, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="left")

    present_fill = PatternFill("solid", fgColor="DCFCE7")
    absent_fill = PatternFill("solid", fgColor="FEE2E2")
    for row in _rows(summary):
        ws.append(row)
        fill = present_fill if row[2] == "Present" else absent_fill
        ws.cell(row=ws.max_row, column=3).fill = fill

    widths = [14, 32, 10, 12, 10, 12]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)

    # A second sheet with the session's quality metrics -- useful when
    # reviewing whether the thresholds are set sensibly.
    meta = wb.create_sheet("Session Info")
    meta.append(["Session", session.name])
    meta.append(["Started", session.started_at or ""])
    meta.append(["Ended", session.ended_at or ""])
    meta.append(["Present", summary.present])
    meta.append(["Absent", summary.absent])
    meta.append(["Total", summary.total])
    meta.append(["Corrections", summary.corrections])
    meta.append(
        ["Mean confidence", round(summary.mean_confidence, 3) if summary.mean_confidence else ""]
    )
    meta.append(
        ["Mean latency (ms)", round(summary.mean_latency_ms, 1) if summary.mean_latency_ms else ""]
    )
    meta.column_dimensions["A"].width = 20
    meta.column_dimensions["B"].width = 32

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue(), (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


def filename_for(summary: SessionSummary, extension: str) -> str:
    date = (summary.session.started_at or "")[:10] or datetime.now().strftime("%Y-%m-%d")
    safe = "".join(
        ch if ch.isalnum() or ch in "-_ " else "_" for ch in summary.session.name
    ).strip().replace(" ", "_")
    return f"attendance_{safe or 'session'}_{date}.{extension}"
