#!/usr/bin/env python3
"""Import a roster from the command line (CSV, TSV or XLSX).

    python scripts/import_roster.py path/to/attendance-sheet.xlsx --name "DA Course"

Prints every validation error with its line number, so a malformed sheet can be
fixed without guessing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import get_settings  # noqa: E402
from app.database.db import init_database  # noqa: E402
from app.database.repo import RosterRepo  # noqa: E402
from app.matching.profile import RosterProfile  # noqa: E402
from app.services.roster_service import RosterService  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--name", default=None, help="roster group name")
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()

    if not args.path.exists():
        print(f"No such file: {args.path}", file=sys.stderr)
        return 1

    settings = get_settings()
    db = init_database(settings.db_path)
    service = RosterService(RosterRepo(db), settings)

    result = service.import_file(
        args.path, args.name or args.path.stem, replace=args.replace
    )

    print(f"Roster    : {result.group_name}")
    print(f"Imported  : {result.imported}")
    if result.duplicates:
        print(f"Duplicates: {len(result.duplicates)} already present")

    if result.errors:
        print(f"\n{len(result.errors)} row(s) could not be imported:")
        for error in result.errors[:25]:
            print(f"  line {error.line:>4}  {error.value!r:16}  {error.reason}")
        if len(result.errors) > 25:
            print(f"  ... and {len(result.errors) - 25} more")

    if result.roster_group_id:
        rolls = service.rolls(result.roster_group_id)
        profile = RosterProfile.from_roster(rolls)
        print(f"\nPattern   : {profile.pattern}  ({len(rolls)} students)")
        for pos in profile.describe()["positions"]:
            print(f"  position {pos['index']}  {pos['class']}  {pos['alphabet']}")

    return 0 if result.imported else 1


if __name__ == "__main__":
    raise SystemExit(main())
