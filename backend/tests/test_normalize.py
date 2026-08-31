"""Normalisation: spoken forms -> character lattice."""

from __future__ import annotations

import pytest

from app.matching.lattice import best_char
from app.matching.normalize import (
    contains_cancel_word,
    normalize,
    normalize_manual,
    tokenize,
)


@pytest.mark.parametrize(
    "text,expected",
    [
        # Glued, already correct
        ("DA26M304", "DA26M304"),
        ("da26m304", "DA26M304"),
        ("  DA26M304  ", "DA26M304"),
        # Punctuation and separators
        ("DA-26-M-304", "DA26M304"),
        ("D.A.2.6.M.3.0.4", "DA26M304"),
        ("DA 26 M 304", "DA26M304"),
        ("DA_26/M,304", "DA26M304"),
        # Character mode with spoken digits
        ("D A two six M three zero four", "DA26M304"),
        ("dee ay two six em three zero four", "DA26M304"),
        # NATO
        ("delta alpha two six mike three zero four", "DA26M304"),
        ("delta alpha twenty six mike three zero four", "DA26M304"),
        # Number phrases
        ("DA twenty six M three zero four", "DA26M304"),
        ("EE twenty five S zero eighty three", "EE25S083"),
        ("EE twenty five S zero sixteen", "EE25S016"),
        # Homophones
        ("D A too six M three oh four", "DA26M304"),
        ("D A two six M three zero for", "DA26M304"),
        # Filler
        ("okay DA26M304 please", "DA26M304"),
        ("um, next, DA26M304", "DA26M304"),
    ],
)
def test_normalises_to_expected_string(text: str, expected: str) -> None:
    assert normalize(text).best_path == expected


def test_oh_is_kept_ambiguous() -> None:
    """'oh' must not be silently resolved -- the roster decides."""
    lattice = normalize("D A two six M three oh four")
    position = lattice.positions[6]
    assert set(position) == {"0", "O"}
    assert position["0"] > position["O"]


def test_eight_prefers_digit_but_keeps_letter() -> None:
    lattice = normalize("eight")
    assert set(lattice.positions[0]) == {"8", "A"}
    assert best_char(lattice.positions[0]) == "8"


def test_contextual_digit_words_need_numeric_context() -> None:
    """'for' is 4 among digits, and ordinary English otherwise."""
    assert normalize("three for five").best_path == "345"
    lattice = normalize("for")
    assert lattice.best_path == ""
    assert "for" in lattice.unknown_tokens or "for" in lattice.dropped_tokens


def test_stopwords_are_dropped_not_spelled() -> None:
    lattice = normalize("okay next please")
    assert lattice.best_path == ""
    assert set(lattice.dropped_tokens) >= {"okay", "next", "please"}


def test_unknown_tokens_are_recorded() -> None:
    lattice = normalize("DA26M304 zzzzzzzz")
    assert lattice.best_path == "DA26M304"
    assert lattice.unknown_tokens == ["zzzzzzzz"]


def test_double_and_triple() -> None:
    assert normalize("double oh seven").best_path == "007"
    assert normalize("triple five").best_path == "555"


def test_spelled_w_and_x() -> None:
    assert normalize("double u").best_path == "W"
    assert normalize("x ray").best_path == "X"


def test_manual_normalisation_does_no_guessing() -> None:
    assert normalize_manual("da26m304") == "DA26M304"
    assert normalize_manual(" da-26-m-304 ") == "DA26M304"
    # No phonetic interpretation at all for typed input.
    assert normalize_manual("oh") == "OH"


def test_cancel_words() -> None:
    assert contains_cancel_word("cancel that")
    assert contains_cancel_word("scratch")
    assert not contains_cancel_word("DA26M304")


def test_tokenize_handles_empty() -> None:
    assert tokenize("") == []
    assert tokenize("   ") == []
    assert normalize("").best_path == ""


def test_long_english_word_is_not_spelled_out() -> None:
    """A hallucinated word must not become eleven characters of noise."""
    lattice = normalize("attendance")
    assert lattice.best_path == ""
