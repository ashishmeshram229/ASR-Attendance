"""Positional structure learned from the roster.

Real roll numbers are not arbitrary strings.  In the roster this was built
against, almost every entry follows ``LLDDLDDD`` -- two letters, two digits, a
letter, three digits -- and each position draws from a small alphabet (position
2 is only ever ``2`` or ``4``, for instance).

That is an enormous amount of free information, and section 13 of the
specification calls for it explicitly under "position-specific character
constraints".  Applying it before matching does two useful things:

* It resolves whole classes of ambiguity for free.  ``"oh"`` at a
  digits-only position is the digit ``0``, full stop -- no roster search
  required, and no chance of the letter ``O`` winning by accident.
* It suppresses impossible readings, which sharpens the posterior and so
  reduces the number of "please confirm" prompts on utterances that were
  never actually ambiguous.

**Rosters are not single-length.** Real ones mix formats -- the sheet this was
built against has 243 eight-character entries and one seven-character entry, and
other cohorts have more.  So the profile is a *family* of per-length profiles
learned from whatever is loaded, and a roll number is judged against the profile
for its own length.  Nothing here is hard-coded to eight characters.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set

from app.matching.lattice import ALPHABET, Lattice, normalise_dist

DIGITS = set("0123456789")
LETTERS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ")

#: A position is treated as constrained only when its length group is big
#: enough for the observed alphabet to be meaningful rather than an accident of
#: a tiny sample.  A length with two members constrains nothing.
MIN_GROUP_FOR_CHAR_CONSTRAINT = 25
#: Weight retained by a reading the profile considers impossible.  Not zero:
#: the roster may simply be incomplete, and a hard zero would make an
#: out-of-roster student unrecognisable rather than merely unlikely.
IMPOSSIBLE_WEIGHT = 0.02
#: Weight retained by a reading of the wrong *class* (letter where the roster
#: only ever has digits).  Class constraints are much more reliable than
#: exact-character constraints, so this is stricter.
WRONG_CLASS_WEIGHT = 0.05

#: Sane bounds for anything that could be a roll number, used when no roster is
#: available yet.  Deliberately wide -- the roster is the real authority.
DEFAULT_MIN_LENGTH = 4
DEFAULT_MAX_LENGTH = 16


@dataclass
class LengthProfile:
    """Per-position statistics for roll numbers of one specific length."""

    length: int
    position_chars: List[Set[str]] = field(default_factory=list)
    position_class: List[str] = field(default_factory=list)
    size: int = 0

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


@dataclass
class RosterProfile:
    """A family of per-length profiles covering a whole roster."""

    by_length: Dict[int, LengthProfile] = field(default_factory=dict)
    size: int = 0

    # -- construction ------------------------------------------------------
    @classmethod
    def from_roster(cls, rolls: Sequence[str]) -> "RosterProfile":
        groups: Dict[int, List[str]] = defaultdict(list)
        for roll in rolls:
            clean = roll.upper()
            if clean:
                groups[len(clean)].append(clean)

        profile = cls(size=sum(len(v) for v in groups.values()))
        for length, members in groups.items():
            lp = LengthProfile(length=length, size=len(members))
            for i in range(length):
                chars = {m[i] for m in members}
                lp.position_chars.append(chars)
                if chars <= DIGITS:
                    lp.position_class.append("D")
                elif chars <= LETTERS:
                    lp.position_class.append("L")
                else:
                    lp.position_class.append("M")
            profile.by_length[length] = lp
        return profile

    # -- inspection --------------------------------------------------------
    @property
    def lengths(self) -> Set[int]:
        """Every roll-number length present in the roster."""
        return set(self.by_length)

    @property
    def min_length(self) -> int:
        return min(self.by_length) if self.by_length else DEFAULT_MIN_LENGTH

    @property
    def max_length(self) -> int:
        return max(self.by_length) if self.by_length else DEFAULT_MAX_LENGTH

    @property
    def dominant_length(self) -> Optional[int]:
        """The length most entries use -- what the UI should default to."""
        if not self.by_length:
            return None
        return max(self.by_length.values(), key=lambda p: p.size).length

    @property
    def pattern(self) -> str:
        """Shape of the dominant length group."""
        dominant = self.dominant_length
        return self.by_length[dominant].pattern if dominant else ""

    def accepts_length(self, length: int) -> bool:
        """Is this a length the roster actually uses?"""
        if not self.by_length:
            return DEFAULT_MIN_LENGTH <= length <= DEFAULT_MAX_LENGTH
        return length in self.by_length

    def describe(self) -> Dict:
        return {
            "size": self.size,
            "lengths": sorted(self.lengths),
            "dominant_length": self.dominant_length,
            "pattern": self.pattern,
            "groups": [
                self.by_length[length].describe() for length in sorted(self.by_length)
            ],
            # Kept flat for the UI, which shows the dominant group by default.
            "length": self.dominant_length,
            "positions": (
                self.by_length[self.dominant_length].describe()["positions"]
                if self.dominant_length
                else []
            ),
        }

    # -- application -------------------------------------------------------
    def constrain(self, lattice: Lattice) -> Lattice:
        """Re-weight a lattice using the positional prior for its own length.

        A lattice whose length no roster entry uses is left untouched: without a
        matching group there is no alignment to apply, and applying another
        length's prior to a misaligned lattice would be actively harmful.
        """
        group = self.by_length.get(len(lattice))
        if group is None or not group.position_chars:
            return lattice

        for idx, dist in enumerate(lattice.positions):
            allowed = group.position_chars[idx]
            klass = group.position_class[idx]
            reweighted: Dict[str, float] = {}
            for ch, weight in dist.items():
                if ch in allowed:
                    reweighted[ch] = weight
                elif klass == "D" and ch not in DIGITS:
                    reweighted[ch] = weight * WRONG_CLASS_WEIGHT
                elif klass == "L" and ch not in LETTERS:
                    reweighted[ch] = weight * WRONG_CLASS_WEIGHT
                elif group.size >= MIN_GROUP_FOR_CHAR_CONSTRAINT:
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


def infer_pattern(rolls: Sequence[str]) -> str:
    """Most common ``L``/``D`` shape in a roster, for import diagnostics."""
    shapes = Counter(
        "".join("L" if c.isalpha() else "D" if c.isdigit() else "?" for c in r.upper())
        for r in rolls
    )
    return shapes.most_common(1)[0][0] if shapes else ""


def infer_lengths(rolls: Sequence[str]) -> Set[int]:
    return {len(r) for r in rolls if r}
