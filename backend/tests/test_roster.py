"""Roster import: CSV, XLSX, validation and error reporting."""

from __future__ import annotations

import io
import zipfile

from app.api.deps import AppContext

CSV = b"""roll_number,name
DA26M001,Student One
DA26M002,Student Two
da26m003,Student Three
"""


def test_csv_import(ctx: AppContext) -> None:
    result = ctx.roster_service.import_bytes(CSV, "roster.csv", "Class A")
    assert result.imported == 3
    assert not result.errors
    rolls = ctx.roster_service.rolls(result.roster_group_id)
    assert "DA26M003" in rolls  # lowercase input was upper-cased


def test_implausible_lengths_are_reported_with_a_line_number(ctx: AppContext) -> None:
    """Only *implausible* lengths are refused -- not merely unusual ones."""
    data = (
        b"roll_number,name\n"
        b"DA26M001,Ok\n"
        b"AB,TooShort\n"
        b"AB12345678901234567,WayTooLong\n"
    )
    result = ctx.roster_service.import_bytes(data, "r.csv", "Class B")
    assert result.imported == 1
    assert len(result.errors) == 2
    assert result.errors[0].line == 3
    assert "4-16 characters" in result.errors[0].reason


def test_mixed_length_roster_keeps_every_student(ctx: AppContext) -> None:
    """The real sheet has 243 eight-character rolls and one seven-character.

    Rejecting the minority format would silently lose a student, which is the
    exact failure this application exists to prevent.
    """
    rows = [b"roll_number,name"]
    rows += [f"DA26M{i:03d},Student {i}".encode() for i in range(1, 21)]
    rows.append(b"IC45387,K S SURAKSHA JAIN")
    result = ctx.roster_service.import_bytes(b"\n".join(rows), "r.csv", "Mixed")

    assert result.imported == 21
    assert not result.errors
    assert ctx.roster_service.lengths(result.roster_group_id) == {7, 8}


def test_profile_learns_a_pattern_per_length(ctx: AppContext) -> None:
    rows = [b"roll_number,name"]
    rows += [f"DA26M{i:03d},S{i}".encode() for i in range(1, 21)]
    rows += [f"IC4538{i},S{i}".encode() for i in range(1, 6)]
    result = ctx.roster_service.import_bytes(b"\n".join(rows), "r.csv", "Shapes")

    profile = ctx.roster_service.profile(result.roster_group_id)
    assert profile.lengths == {7, 8}
    assert profile.by_length[8].pattern == "LLDDLDDD"
    assert profile.by_length[7].pattern == "LLDDDDD"
    assert profile.dominant_length == 8
    assert profile.accepts_length(7)
    assert not profile.accepts_length(9)


def test_duplicates_within_the_file_are_reported(ctx: AppContext) -> None:
    data = b"roll_number,name\nDA26M001,A\nDA26M001,B\n"
    result = ctx.roster_service.import_bytes(data, "r.csv", "Class C")
    assert result.imported == 1
    assert any("Duplicate" in e.reason for e in result.errors)


def test_alternative_headers_are_understood(ctx: AppContext) -> None:
    """Real exports say 'Roll No.' and split the name into two columns."""
    data = b"First name,Surname,Roll No.,Attendance\nA,ANUSHA,ee25s083,\nB,NIDHI,da26c001,\n"
    result = ctx.roster_service.import_bytes(data, "sheet.csv", "Class D")
    assert result.imported == 2
    students = ctx.roster_service.students(result.roster_group_id)
    names = {s.roll_number: s.name for s in students}
    assert names["EE25S083"] == "A ANUSHA"


def test_mislabelled_first_name_column_does_not_pollute_names(ctx: AppContext) -> None:
    """A "First name" column that actually holds the roll number is a mislabel.

    This is the exact shape of the real attendance sheet: column A is headed
    "First name" but repeats the roll number, so a naive first+surname join
    yields "AE23B036 Chinmay Borker" for every student.
    """
    data = (
        b"First name,Surname,Roll No.,Attendance\n"
        b"ae23b036,Chinmay Borker,ae23b036,\n"
        b"da26m304,ABHINAV MISHRA,da26m304,\n"
    )
    result = ctx.roster_service.import_bytes(data, "attendance-sheet.csv", "Class M")
    names = {s.roll_number: s.name for s in ctx.roster_service.students(result.roster_group_id)}
    assert names["AE23B036"] == "Chinmay Borker"
    assert names["DA26M304"] == "ABHINAV MISHRA"


def test_name_falls_back_when_every_column_echoes_the_roll(ctx: AppContext) -> None:
    data = b"First name,Surname,Roll No.\nda26m304,da26m304,da26m304\n"
    result = ctx.roster_service.import_bytes(data, "r.csv", "Class N")
    students = ctx.roster_service.students(result.roster_group_id)
    assert students[0].roll_number == "DA26M304"
    assert students[0].name == ""  # better empty than a duplicated roll number


def test_headerless_file_is_still_importable(ctx: AppContext) -> None:
    data = b"DA26M001,One\nDA26M002,Two\nDA26M003,Three\n"
    result = ctx.roster_service.import_bytes(data, "r.csv", "Class E")
    assert result.imported == 3


def test_semicolon_delimiter(ctx: AppContext) -> None:
    data = b"roll_number;name\nDA26M001;One\nDA26M002;Two\nDA26M003;Three\n"
    result = ctx.roster_service.import_bytes(data, "r.csv", "Class F")
    assert result.imported == 3


def test_empty_file_reports_an_error(ctx: AppContext) -> None:
    result = ctx.roster_service.import_bytes(b"", "r.csv", "Class G")
    assert result.imported == 0
    assert result.errors


def test_xlsx_import(ctx: AppContext) -> None:
    payload = _make_xlsx(
        [
            ["First name", "Surname", "Roll No.", "Attendance"],
            ["A", "ANUSHA", "ee25s083", ""],
            ["B", "NIDHI UDAY", "da26c001", ""],
            ["C", "RANJITH", "ce26s009", ""],
        ]
    )
    result = ctx.roster_service.import_bytes(payload, "attendance-sheet.xlsx", "Class H")
    assert result.imported == 3
    assert set(ctx.roster_service.rolls(result.roster_group_id)) == {
        "EE25S083", "DA26C001", "CE26S009"
    }


def test_xlsx_trailing_blank_rows_are_ignored(ctx: AppContext) -> None:
    rows = [["Roll No.", "Name"], ["DA26M001", "One"]] + [["", ""]] * 50
    result = ctx.roster_service.import_bytes(_make_xlsx(rows), "s.xlsx", "Class I")
    assert result.imported == 1
    assert not result.errors


def test_manual_add_validates_bounds_not_a_fixed_length(ctx: AppContext) -> None:
    group_id = ctx.roster_repo.create_group("Class J")
    ok, error = ctx.roster_service.add_student(group_id, "AB", "TooShort")
    assert not ok
    assert "4-16" in error

    # Both a 7- and an 8-character roll number are perfectly valid.
    assert ctx.roster_service.add_student(group_id, "da26m001", "Eight")[0]
    assert ctx.roster_service.add_student(group_id, "ic45387", "Seven")[0]


def test_manual_add_rejects_duplicates(ctx: AppContext) -> None:
    group_id = ctx.roster_repo.create_group("Class K")
    ctx.roster_service.add_student(group_id, "DA26M001", "One")
    ok, error = ctx.roster_service.add_student(group_id, "DA26M001", "Again")
    assert not ok
    assert "already" in error


def _make_xlsx(rows) -> bytes:
    """Build a minimal XLSX with inline strings, no openpyxl required."""
    def esc(v: str) -> str:
        return (
            str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )

    sheet_rows = []
    for r_idx, row in enumerate(rows, start=1):
        cells = []
        for c_idx, value in enumerate(row):
            ref = f"{chr(ord('A') + c_idx)}{r_idx}"
            if value == "":
                cells.append(f'<c r="{ref}"/>')
            else:
                cells.append(
                    f'<c r="{ref}" t="inlineStr"><is><t>{esc(value)}</t></is></c>'
                )
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    sheet = (
        f'<?xml version="1.0"?><worksheet xmlns="{ns}"><sheetData>'
        f'{"".join(sheet_rows)}</sheetData></worksheet>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("xl/worksheets/sheet1.xml", sheet)
        zf.writestr(
            "xl/workbook.xml",
            f'<?xml version="1.0"?><workbook xmlns="{ns}"><sheets>'
            f'<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
    return buffer.getvalue()
