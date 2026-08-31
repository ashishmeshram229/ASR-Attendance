"""Transcript -> character lattice normalisation.

This is the layer that turns whatever the ASR produced -- ``"D A two five M oh
one six"``, ``"da25m0i6"``, ``"DA twenty five M oh sixteen"`` -- into a
positional character lattice that the roster-aware matcher can score.

Design notes
------------
* The parser is **structure aware**.  It knows it is looking at an 8-character
  identifier, so ``"for"`` becomes ``4`` and ``"to"`` becomes ``2`` -- but only
  when numeric context supports it, so a stray English word does not silently
  become a digit.
* Ambiguity is *preserved*, not resolved.  ``"oh"`` yields a distribution, not
  a guess.  Resolution is the roster's job.
* Nothing is ever silently dropped without being recorded: unknown and dropped
  tokens end up on the lattice so the debug panel and the confidence model can
  both see them.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence, Set, Tuple

from app.matching.lattice import ALPHABET, Lattice, certain
from app.matching.vocab import (
    AMBIGUOUS_WORDS,
    CANCEL_WORDS,
    CONTEXTUAL_DIGIT_WORDS,
    DIGIT_WORDS,
    LETTER_WORDS,
    MULTIPLIER_WORDS,
    NATO_WORDS,
    STOPWORDS,
    TEEN_WORDS,
    TENS_WORDS,
    UNIT_WORDS,
)

#: Fallback when no roster is loaded yet.  The roster is the real authority.
DEFAULT_ROLL_LENGTHS = frozenset({8})

_SEPARATORS = re.compile(r"[\s\-_.,;:/\\|()\[\]{}'\"!?*+=<>#@~`^%$]+")
_TRAILING_JUNK = re.compile(r"[^A-Za-z0-9]+$")


def tokenize(text: str) -> List[str]:
    """Split a raw transcript into lowercase tokens."""
    if not text:
        return []
    cleaned = _SEPARATORS.sub(" ", text.strip().lower())
    return [t for t in cleaned.split(" ") if t]


def contains_cancel_word(text: str) -> bool:
    return bool(CANCEL_WORDS.intersection(tokenize(text)))


def _parse_number_phrase(tokens: Sequence[str], i: int) -> Optional[Tuple[str, int]]:
    """Greedily read a spoken number starting at ``tokens[i]``.

    Returns ``(digits, tokens_consumed)`` or ``None``.  Handles ``"sixteen"``
    -> ``16``, ``"twenty five"`` -> ``25`` and ``"one hundred sixteen"`` ->
    ``116``.  Deliberately does **not** merge bare unit words (``"two five"``
    stays two separate positions) because merging them would be lossy and the
    per-digit path already produces the same string.
    """
    tok = tokens[i]

    if tok in TEEN_WORDS:
        return TEEN_WORDS[tok], 1

    if tok in TENS_WORDS:
        base = TENS_WORDS[tok]
        # "twenty five" -> 25
        if i + 1 < len(tokens) and tokens[i + 1] in UNIT_WORDS:
            return str(base + UNIT_WORDS[tokens[i + 1]]), 2
        return str(base), 1

    # "one hundred sixteen" / "two hundred five"
    if tok in UNIT_WORDS and i + 1 < len(tokens) and tokens[i + 1] == "hundred":
        value = UNIT_WORDS[tok] * 100
        consumed = 2
        j = i + 2
        if j < len(tokens):
            if tokens[j] in TEEN_WORDS:
                value += int(TEEN_WORDS[tokens[j]])
                consumed += 1
            elif tokens[j] in TENS_WORDS:
                value += TENS_WORDS[tokens[j]]
                consumed += 1
                if j + 1 < len(tokens) and tokens[j + 1] in UNIT_WORDS:
                    value += UNIT_WORDS[tokens[j + 1]]
                    consumed += 1
            elif tokens[j] in UNIT_WORDS:
                value += UNIT_WORDS[tokens[j]]
                consumed += 1
        return str(value), consumed

    return None


def _looks_spellable(token: str) -> bool:
    """Should an unrecognised alphanumeric token be expanded character by character?

    Roll numbers arrive glued together far more often than they arrive as
    English, so we are generous -- but not so generous that ``"attendance"``
    becomes ten characters of noise.
    """
    if not token.isalnum():
        return False
    if any(ch.isdigit() for ch in token):
        return True
    if token in STOPWORDS:
        return False
    # A short pure-alpha run such as "da" or "dam" is almost certainly spelled
    # letters; anything longer is probably a real word the ASR hallucinated.
    return len(token) <= 4


def _has_numeric_neighbour(tokens: Sequence[str], i: int) -> bool:
    """True when the token at ``i`` sits next to something clearly numeric."""
    for j in (i - 1, i + 1):
        if 0 <= j < len(tokens):
            neighbour = tokens[j]
            if neighbour in DIGIT_WORDS or neighbour in TEEN_WORDS or neighbour in TENS_WORDS:
                return True
            if any(ch.isdigit() for ch in neighbour):
                return True
    return False


def normalize(
    text: str,
    *,
    roll_lengths: Optional[Iterable[int]] = None,
) -> Lattice:
    """Convert a transcript into a :class:`Lattice`.

    ``roll_lengths`` is the set of identifier lengths the roster actually uses.
    It is advisory: it is used only to choose between equally plausible readings
    of a length-ambiguous token, never to truncate or pad the result.  A lattice
    whose length matches nothing is a legitimate (and informative) outcome --
    the matcher handles it via edit distance.

    Rosters mix formats, so this takes a *set*: a roster with both 7- and
    8-character entries accepts either without preferring one.
    """
    lengths: Set[int] = {int(n) for n in (roll_lengths or DEFAULT_ROLL_LENGTHS) if n}
    tokens = tokenize(text)
    segments: List[List[List[dict]]] = []
    unknown: List[str] = []
    dropped: List[str] = []
    i = 0

    while i < len(tokens):
        token = _TRAILING_JUNK.sub("", tokens[i])
        if not token:
            i += 1
            continue

        # ---- multi-token reductions -------------------------------------
        # Checked before the multiplier rule, or "double u" would be read as
        # "two of the letter U" instead of the letter W.
        if i + 1 < len(tokens):
            pair = f"{token}{_TRAILING_JUNK.sub('', tokens[i + 1])}"
            if pair in ("doubleu", "doubleyou"):
                segments.append([[certain("W")]])
                i += 2
                continue
            if pair == "xray":
                segments.append([[certain("X")]])
                i += 2
                continue

        if token in MULTIPLIER_WORDS and i + 1 < len(tokens):
            repeat = MULTIPLIER_WORDS[token]
            sub = _single_token_dist(tokens[i + 1], tokens, i + 1)
            if sub is not None:
                segments.append([[dict(d) for _ in range(repeat) for d in sub]])
                i += 2
                continue

        # ---- spoken multi-digit numbers ---------------------------------
        phrase = _parse_number_phrase(tokens, i)
        if phrase is not None:
            digits, consumed = phrase
            segments.append([[certain(ch) for ch in digits]])
            i += consumed
            continue

        # ---- single token ------------------------------------------------
        options = _token_options(token, tokens, i)
        if options is None:
            (dropped if token in STOPWORDS else unknown).append(token)
        else:
            segments.append(options)
        i += 1

    chosen = _select_segments(segments, lengths)

    lattice = Lattice()
    lattice.unknown_tokens = unknown
    lattice.dropped_tokens = dropped
    for dist in chosen:
        lattice.append(dist)
    return lattice


def _select_segments(
    segments: List[List[List[dict]]], roll_lengths: Set[int]
) -> List[dict]:
    """Choose one reading per token, preferring a total the roster can use.

    Some spoken tokens are ambiguous in *length*, not just in content: the ASR
    token ``"ee"`` is either the single letter ``E`` (spelled aloud) or the two
    letters ``EE`` (a roster prefix such as ``EE25S083``).  Resolving that per
    token is impossible; resolving it against the known identifier length is
    trivial, so the parser keeps both readings and picks the combination that
    produces a well-formed roll number.

    Falls back to the primary reading when no combination fits, which keeps a
    genuinely malformed utterance malformed rather than forcing it into shape.
    """
    primary = [d for seg in segments for d in seg[0]]
    if not roll_lengths or len(primary) in roll_lengths:
        return primary

    flexible = [i for i, seg in enumerate(segments) if len(seg) > 1]
    if not flexible or len(flexible) > 10:
        return primary

    best: Optional[List[dict]] = None
    best_changes = None
    for mask in range(1, 1 << len(flexible)):
        picks = {
            flexible[b]: 1
            for b in range(len(flexible))
            if mask & (1 << b)
        }
        combo = [
            d
            for idx, seg in enumerate(segments)
            for d in seg[picks.get(idx, 0)]
        ]
        if len(combo) not in roll_lengths:
            continue
        changes = bin(mask).count("1")
        if best_changes is None or changes < best_changes:
            best, best_changes = combo, changes
            if changes == 1:
                break
    return best if best is not None else primary


def _token_options(
    token: str, tokens: Sequence[str], index: int
) -> Optional[List[List[dict]]]:
    """All readings of a token, most likely first.

    A second reading is offered only where the *length* differs, since that is
    the ambiguity :func:`_select_segments` can actually resolve.
    """
    primary = _single_token_dist(token, tokens, index)
    if primary is None:
        return None

    options = [primary]
    if (
        token in LETTER_WORDS
        and len(token) > 1
        and token.isalpha()
        and len(token) != len(primary)
    ):
        options.append([certain(ch) for ch in token])
    return options


def _single_token_dist(
    token: str, tokens: Sequence[str], index: int
) -> Optional[List[dict]]:
    """Expand one token into a list of character distributions."""
    # Order matters: the most specific vocabularies win.
    if token in NATO_WORDS:
        return [certain(NATO_WORDS[token])]

    if token in AMBIGUOUS_WORDS:
        return [dict(AMBIGUOUS_WORDS[token])]

    if token in DIGIT_WORDS:
        return [certain(DIGIT_WORDS[token])]

    if token in LETTER_WORDS:
        return [certain(LETTER_WORDS[token])]

    if token in CONTEXTUAL_DIGIT_WORDS:
        if _has_numeric_neighbour(tokens, index):
            return [certain(CONTEXTUAL_DIGIT_WORDS[token])]
        # Without numeric context these are ordinary English words.
        return None

    if token in STOPWORDS:
        return None

    if len(token) == 1 and token.upper() in ALPHABET:
        return [certain(token)]

    if _looks_spellable(token):
        out: List[dict] = []
        for ch in token:
            if ch.upper() in ALPHABET:
                out.append(certain(ch))
        return out or None

    return None


def normalize_manual(text: str) -> str:
    """Strict normalisation for *typed* input -- no phonetic guessing at all."""
    return "".join(ch for ch in (text or "").upper() if ch in ALPHABET)
