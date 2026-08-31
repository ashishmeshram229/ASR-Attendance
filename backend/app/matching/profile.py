"""Positional structure learned from the roster.

Real roll numbers are not arbitrary 8-character strings.  In this deployment
every entry follows ``LLDDLDDD`` -- two letters, two digits, a letter, three
digits -- and each position draws from a small alphabet (position 2 is only
ever ``2`` or ``4``, for instance).

That is an enormous amount of free information, and section 13 of the
specification calls for it explicitly under "position-specific character
constraints".  Applying it before matching does two useful things:

* It resolves whole classes of ambiguity for free.  ``"oh"`` at a
  digits-only position is the digit ``0``, full stop -- no roster search
  required, and no chance of the letter ``O`` winning by accident.
* It suppresses impossible readings, which sharpens the posterior and so
  reduces the number of "please confirm" prompts on utterances that were
  never actually ambiguous.

The profile is *learned*, never hard-coded: a roster with a different shape
simply produces a different profile, and a roster with no consistent shape
produces a permissive one that changes nothing.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set

from app.matching.lattice import ALPHABET, Lattice, normalise_dist

DIGITS = set("0123456789")
LETTERS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ")

#: A position is treated as constrained only when the roster is big enough for
#: the observed alphabet to be meaningful rather than an accident of a tiny
#: sample.
MIN_ROSTER_FOR_CHAR_CONSTRAINT = 25
#: Weight retained by a reading the profile considers impossible.  Not zero:
#: the roster may simply be incomplete, and a hard zero would make an
#: out-of-roster student unrecognisable rather than merely unlikely.
IMPOSSIBLE_WEIGHT = 0.02
#: Weight retained by a reading of the wrong *class* (letter where the roster
#: only ever has digits).  Class constraints are much more reliable than
#: exact-character constraints, so this is stricter.
WRONG_CLASS_WEIGHT = 0.05


@dataclass
class RosterProfile:
    """Per-position character statistics derived from a roster."""

    length: int = 8
    #: Characters actually observed at each position.
    position_chars: List[Set[str]] = field(default_factory=list)
    #: ``"D"`` (digits only), ``"L"`` (letters only) or ``"M"`` (mixed).
    position_class: List[str] = field(default_factory=list)
    size: int = 0

    @classmethod
    def from_roster(
        cls, rolls: Sequence[str], *, expected_length: int = 8
    ) -> "RosterProfile":
        clean = [r.upper() for r in rolls if len(r) == expected_length]
        profile = cls(length=expected_length, size=len(clean))
        if not clean:
            profile.position_chars = [set(ALPHABET) for _ in range(expected_length)]
            profile.position_class = ["M"] * expected_length
            return profile

        for i in range(expected_length):
            chars = {r[i] for r in clean}
            profile.position_chars.append(chars)
            if chars <= DIGITS:
                profile.position_class.append("D")
            elif chars <= LETTERS:
                profile.position_class.append("L")
            else:
                profile.position_class.append("M")
        return profile

    # -- application -------------------------------------------------------
    def constrain(self, lattice: Lattice) -> Lattice:
        """Re-weight a lattice using the positional prior.

        Only applied when the lattice length matches the roster length -- a
        length mismatch means the alignment is unknown, and applying a
        positional prior to a misaligned lattice would be actively harmful.
        """
        if len(lattice) != self.length or not self.position_chars:
            return lattice

        for idx, dist in enumerate(lattice.positions):
            allowed = self.position_chars[idx]
            klass = self.position_class[idx]
            reweighted: Dict[str, float] = {}
            for ch, weight in dist.items():
                if ch in allowed:
                    reweighted[ch] = weight
                elif klass == "D" and ch not in DIGITS:
                    reweighted[ch] = weight * WRONG_CLASS_WEIGHT
                elif klass == "L" and ch not in LETTERS:
                    reweighted[ch] = weight * WRONG_CLASS_WEIGHT
                elif self.size >= MIN_ROSTER_FOR_CHAR_CONSTRAINT:
                    reweighted[ch] = weight * IMPOSSIBLE_WEIGHT
                else:
                    reweighted[ch] = weight

            # Where a reading was suppressed for being the wrong class, offer
            # the class-appropriate twin instead: "oh" at a digit position is
            # the digit 0, and the whole point of the profile is to say so.
            for ch, weight in list(dist.items()):
                twin = self._class_twin(ch, klass)
                if twin and twin in allowed:
                    reweighted[twin] = max(reweighted.get(twin, 0.0), weight * 0.9)

            cleaned = normalise_dist(reweighted)
            if cleaned:
                lattice.positions[idx] = cleaned
        return lattice

    @staticmethod
    def _class_twin(ch: str, klass: str) -> Optional[str]:
        """The digit/letter counterpart of a character, where one exists."""
        if klass == "D":
            return {"O": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2",
                    "G": "6", "T": "7", "A": "4", "E": "3"}.get(ch)
        if klass == "L":
            return {"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z",
                    "6": "G", "7": "T", "4": "A", "3": "E"}.get(ch)
        return None

    # -- reporting ---------------------------------------------------------
    @property
    def pattern(self) -> str:
        """Compact shape string, e.g. ``LLDDLDDD``."""
        return "".join(self.position_class)

    def describe(self) -> Dict:
        return {
            "length": self.length,
            "size": self.size,
            "pattern": self.pattern,
            "positions": [
                {
                    "index": i,
                    "class": self.position_class[i],
                    "alphabet": "".join(sorted(self.position_chars[i])),
                    "distinct": len(self.position_chars[i]),
                }
                for i in range(len(self.position_chars))
            ],
        }


def infer_pattern(rolls: Sequence[str]) -> str:
    """Most common ``L``/``D`` shape in a roster, for import diagnostics."""
    shapes = Counter(
        "".join("L" if c.isalpha() else "D" if c.isdigit() else "?" for c in r.upper())
        for r in rolls
    )
    return shapes.most_common(1)[0][0] if shapes else ""
