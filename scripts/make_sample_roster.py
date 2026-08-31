#!/usr/bin/env python3
"""Generate a synthetic sample roster for trying the app out.

Deliberately shaped like a real one (LLDDLDDD, several prefix families) so the
positional profile has something meaningful to learn.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

PREFIXES = ["DA26M", "DA26C", "EE25S", "CE23S", "MM23B", "ED23D"]
FIRST = ["Aarav", "Diya", "Ishan", "Kavya", "Rohan", "Ananya", "Vihaan",
         "Meera", "Arjun", "Saanvi", "Kabir", "Riya", "Neel", "Tara"]
LAST = ["Sharma", "Iyer", "Reddy", "Nair", "Patel", "Bose", "Menon",
        "Khan", "Gupta", "Rao", "Desai", "Joshi"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path,
                        default=Path("data/roster/sample_roster.csv"))
    parser.add_argument("--per-prefix", type=int, default=7)
    args = parser.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    n = 0
    for prefix in PREFIXES:
        for i in range(1, args.per_prefix + 1):
            name = f"{FIRST[n % len(FIRST)]} {LAST[n % len(LAST)]}"
            rows.append((f"{prefix}{i:03d}", name))
            n += 1

    with args.out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["roll_number", "name"])
        writer.writerows(rows)

    print(f"Wrote {len(rows)} students to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
