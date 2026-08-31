"""Roster import, validation and management.

Accepts CSV, TSV and XLSX.  Column detection is by header name with a
positional fallback, because real attendance sheets exported from a university
portal rarely use the exact headers a specification asks for -- the sheet this
was built against has ``First name / Surname / Roll No. / Attendance``.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from app.config import Settings
from app.core.models import (
    RosterGroup,
    RosterImportError,
    RosterImportResult,
    Student,
)
from app.database.repo import RosterRepo
from app.matching.normalize import normalize_manual
from app.matching.profile import RosterProfile, infer_lengths, infer_pattern

_XL_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

_ROLL_HEADERS = {
    "roll", "rollno", "rollnumber", "roll_no", "roll no", "roll no.",
    "rollnum", "regno", "registration", "registrationnumber", "id",
    "studentid", "student_id", "roll number",
}
_NAME_HEADERS = {
    "name", "studentname", "student", "fullname", "full name", "student name",
}
_FIRST_HEADERS = {"first", "firstname", "first name", "givenname"}
_LAST_HEADERS = {"last", "lastname", "surname", "last name", "familyname"}


def _key(value: str) -> str:
    return re.sub(r"[^a-z]", "", (value or "").strip().lower())


class RosterService:
    def __init__(self, repo: RosterRepo, settings: Settings) -> None:
        self.repo = repo
        self.settings = settings

    # ------------------------------------------------------------ parsing --
    def parse_rows(self, data: bytes, filename: str) -> List[List[str]]:
        """Return a list of raw cell rows from CSV, TSV or XLSX bytes."""
        suffix = Path(filename).suffix.lower()
        if suffix in (".xlsx", ".xlsm"):
            return self._parse_xlsx(data)
        return self._parse_delimited(data, tab=suffix == ".tsv")

    @staticmethod
    def _parse_delimited(data: bytes, *, tab: bool = False) -> List[List[str]]:
        text = data.decode("utf-8-sig", errors="replace")
        if tab:
            dialect = csv.excel_tab
        else:
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel
        return [row for row in csv.reader(io.StringIO(text), dialect)]

    @staticmethod
    def _parse_xlsx(data: bytes) -> List[List[str]]:
        """Minimal XLSX reader.

        Deliberately dependency-free: openpyxl is only needed for *writing*
        exports, and requiring it to read a roster would make ``setup.sh``
        fail harder than it needs to on a machine with a broken wheel cache.
        """
        rows: List[List[str]] = []
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            shared: List[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                shared = [
                    "".join(t.text or "" for t in si.iter(f"{_XL_NS}t"))
                    for si in root.iter(f"{_XL_NS}si")
                ]
            sheets = [n for n in zf.namelist() if n.startswith("xl/worksheets/sheet")]
            if not sheets:
                return rows
            sheet = ET.fromstring(zf.read(sorted(sheets)[0]))
            for row in sheet.iter(f"{_XL_NS}row"):
                cells: Dict[int, str] = {}
                for cell in row.iter(f"{_XL_NS}c"):
                    ref = cell.get("r") or ""
                    col_letters = re.match(r"[A-Z]+", ref)
                    if not col_letters:
                        continue
                    col = _col_index(col_letters.group(0))
                    cell_type = cell.get("t")
                    value_el = cell.find(f"{_XL_NS}v")
                    inline = cell.find(f"{_XL_NS}is")
                    if cell_type == "s" and value_el is not None:
                        idx = int(value_el.text or "0")
                        value = shared[idx] if idx < len(shared) else ""
                    elif inline is not None:
                        value = "".join(t.text or "" for t in inline.iter(f"{_XL_NS}t"))
                    elif value_el is not None:
                        value = value_el.text or ""
                    else:
                        value = ""
                    cells[col] = value
                if cells:
                    width = max(cells) + 1
                    rows.append([cells.get(i, "") for i in range(width)])
                else:
                    rows.append([])
        return rows

    # --------------------------------------------------------- extraction --
    def extract_students(
        self, rows: Sequence[Sequence[str]]
    ) -> Tuple[List[Tuple[str, str]], List[RosterImportError]]:
        """Pull ``(roll_number, name)`` pairs out of raw rows."""
        errors: List[RosterImportError] = []
        if not rows:
            return [], [RosterImportError(line=0, value="", reason="File is empty")]

        header_idx, mapping = self._locate_header(rows)
        if mapping is None:
            return [], [
                RosterImportError(
                    line=1,
                    value=", ".join(str(c) for c in rows[0][:6]),
                    reason="Could not find a roll-number column",
                )
            ]

        roll_col = mapping["roll"]
        name_col = mapping.get("name")
        first_col = mapping.get("first")
        last_col = mapping.get("last")

        out: List[Tuple[str, str]] = []
        seen: Dict[str, int] = {}
        low = self.settings.roll_min_length
        high = self.settings.roll_max_length

        for offset, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
            if not row or roll_col >= len(row):
                continue
            raw = (row[roll_col] or "").strip()
            if not raw:
                continue

            roll = normalize_manual(raw)
            name = self._compose_name(row, name_col, first_col, last_col, roll)

            # Length is *not* validated against a fixed number: a roster may
            # legitimately mix 7- and 8-character roll numbers, and rejecting
            # the minority format would quietly lose real students.  Only
            # implausible lengths are refused.
            if not low <= len(roll) <= high:
                errors.append(
                    RosterImportError(
                        line=offset,
                        value=raw,
                        reason=(
                            f"Roll number must be {low}-{high} characters "
                            f"(got {len(roll)})"
                        ),
                    )
                )
                continue
            if roll in seen:
                errors.append(
                    RosterImportError(
                        line=offset,
                        value=raw,
                        reason=f"Duplicate of the entry on line {seen[roll]}",
                    )
                )
                continue

            seen[roll] = offset
            out.append((roll, name))

        if not out and not errors:
            errors.append(
                RosterImportError(line=0, value="", reason="No roll numbers found")
            )
        return out, errors

    def _locate_header(
        self, rows: Sequence[Sequence[str]]
    ) -> Tuple[int, Optional[Dict[str, int]]]:
        """Find the header row and map logical columns onto indices."""
        for idx, row in enumerate(rows[:10]):
            mapping: Dict[str, int] = {}
            for col, cell in enumerate(row):
                k = _key(str(cell))
                if not k:
                    continue
                if k in _ROLL_HEADERS and "roll" not in mapping:
                    mapping["roll"] = col
                elif k in _NAME_HEADERS and "name" not in mapping:
                    mapping["name"] = col
                elif k in _FIRST_HEADERS and "first" not in mapping:
                    mapping["first"] = col
                elif k in _LAST_HEADERS and "last" not in mapping:
                    mapping["last"] = col
            if "roll" in mapping:
                return idx, mapping

        # No recognisable header: fall back to "the first column that looks
        # like roll numbers", which handles headerless exports.
        width = max((len(r) for r in rows[:20]), default=0)
        for col in range(width):
            hits = sum(
                1
                for row in rows[:20]
                if col < len(row)
                and self.settings.roll_min_length
                <= len(normalize_manual(str(row[col])))
                <= self.settings.roll_max_length
            )
            if hits >= 3:
                name_col = 1 if col == 0 and width > 1 else 0
                return -1, {"roll": col, "name": name_col}
        return 0, None

    @staticmethod
    def _compose_name(
        row: Sequence[str],
        name_col: Optional[int],
        first_col: Optional[int],
        last_col: Optional[int],
        roll: str = "",
    ) -> str:
        """Build a display name, ignoring columns that merely repeat the roll number.

        Real exports mislabel columns.  The sheet this was built against has a
        column headed "First name" that actually contains the roll number, so a
        naive first+surname join produces "AE23B036 Chinmay Borker" for every
        student.  A name part that *is* the roll number is a mislabelled column,
        not a name, so it is dropped.
        """

        def cell(i: Optional[int]) -> str:
            return (row[i] or "").strip() if i is not None and i < len(row) else ""

        def is_roll_echo(value: str) -> bool:
            return bool(roll) and normalize_manual(value) == roll

        if name_col is not None:
            direct = cell(name_col)
            if direct and not is_roll_echo(direct):
                return direct

        parts = [
            part
            for part in (cell(first_col), cell(last_col))
            if part and not is_roll_echo(part)
        ]
        joined = " ".join(parts).strip()
        if joined:
            return joined

        # Every candidate column echoed the roll number: prefer a non-empty
        # cell elsewhere in the row over returning nothing at all.
        for value in row:
            text = (value or "").strip()
            if text and not is_roll_echo(text) and normalize_manual(text) != roll:
                return text
        return ""

    # ------------------------------------------------------------- import --
    def import_bytes(
        self, data: bytes, filename: str, group_name: str, *, replace: bool = False
    ) -> RosterImportResult:
        rows = self.parse_rows(data, filename)
        students, errors = self.extract_students(rows)

        result = RosterImportResult(group_name=group_name, errors=errors)
        if not students:
            return result

        group_id = self.repo.create_group(group_name, replace=replace)
        inserted, duplicates = self.repo.add_students(group_id, students)
        result.roster_group_id = group_id
        result.imported = inserted
        result.duplicates = duplicates
        result.skipped = len(students) - inserted
        return result

    def import_file(
        self, path: Path, group_name: Optional[str] = None, *, replace: bool = False
    ) -> RosterImportResult:
        path = Path(path)
        return self.import_bytes(
            path.read_bytes(), path.name, group_name or path.stem, replace=replace
        )

    # ------------------------------------------------------------ queries --
    def students(self, group_id: int) -> List[Student]:
        return self.repo.list_students(group_id)

    def rolls(self, group_id: int) -> List[str]:
        return [s.roll_number for s in self.repo.list_students(group_id)]

    def profile(self, group_id: int) -> RosterProfile:
        return RosterProfile.from_roster(self.rolls(group_id))

    def lengths(self, group_id: int) -> set:
        """The roll-number lengths this roster actually uses."""
        return infer_lengths(self.rolls(group_id))

    def groups(self) -> List[RosterGroup]:
        return self.repo.list_groups()

    def pattern(self, group_id: int) -> str:
        return infer_pattern(self.rolls(group_id))

    def add_student(self, group_id: int, roll: str, name: str) -> Tuple[bool, str]:
        clean = normalize_manual(roll)
        low, high = self.settings.roll_min_length, self.settings.roll_max_length
        if not low <= len(clean) <= high:
            return False, f"Roll number must be {low}-{high} characters"
        inserted, duplicates = self.repo.add_students(group_id, [(clean, name)])
        if duplicates:
            return False, f"{clean} is already on this roster"
        return inserted == 1, ""


def _col_index(letters: str) -> int:
    """``A`` -> 0, ``Z`` -> 25, ``AA`` -> 26."""
    total = 0
    for ch in letters:
        total = total * 26 + (ord(ch) - ord("A") + 1)
    return total - 1
