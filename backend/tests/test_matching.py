"""Roster-aware matching, confidence calibration and the safety policy."""

from __future__ import annotations

import pytest

from app.matching.confusion import ConfusionModel, seed_score
from app.matching.decision import Decision, DecisionThresholds, decide
from app.matching.distance import plain_levenshtein, similarity
from app.matching.lattice import Lattice
from app.matching.matcher import match
from app.matching.normalize import normalize
from app.matching.profile import RosterProfile
from tests.conftest import synthetic_roster

ROSTER = [roll for roll, _ in synthetic_roster()]
PROFILE = RosterProfile.from_roster(ROSTER)
THRESHOLDS = DecisionThresholds()


def run(text: str, *, present=None, roster=None):
    rolls = roster or ROSTER
    lattice = normalize(text)
    lattice = RosterProfile.from_roster(rolls).constrain(lattice)
    result = match(lattice, rolls)
    return result, decide(result, thresholds=THRESHOLDS, already_present=present or set())


# --------------------------------------------------------------- accuracy --
@pytest.mark.parametrize(
    "text,expected",
    [
        ("DA26M004", "DA26M004"),
        ("da26m004", "DA26M004"),
        ("D A two six M zero zero four", "DA26M004"),
        ("delta alpha two six mike oh oh four", "DA26M004"),
        ("DA26M0O4", "DA26M004"),      # O for 0
        ("DA26MOO4", "DA26M004"),      # both
        ("DA26M0O4", "DA26M004"),
        ("EE25S0O7", "EE25S007"),
        ("DA26MO12", "DA26M012"),
        ("CE23S0I2", "CE23S012"),      # I for 1
        ("MM23B0I1", "MM23B011"),
    ],
)
def test_recovers_correct_roll(text: str, expected: str) -> None:
    _, decision = run(text)
    assert decision.candidate is not None
    assert decision.candidate.roll_number == expected


def test_exact_match_is_confident_enough_to_auto_confirm() -> None:
    _, decision = run("DA26M004")
    assert decision.decision == Decision.AUTO_CONFIRMED
    assert decision.confidence >= 0.95


def test_o_for_zero_still_auto_confirms_because_roster_disambiguates() -> None:
    """No roster entry has a letter in that position, so there is no real doubt."""
    _, decision = run("DA26MO04")
    assert decision.candidate.roll_number == "DA26M004"
    assert decision.decision == Decision.AUTO_CONFIRMED


# ------------------------------------------------------------- safety ------
def test_noise_is_rejected_not_guessed() -> None:
    _, decision = run("okay next please")
    assert decision.decision == Decision.EMPTY
    assert not decision.marks_attendance


def test_unrelated_speech_does_not_mark_anyone() -> None:
    _, decision = run("could everyone please settle down")
    assert not decision.marks_attendance


def test_roll_not_on_roster_is_rejected() -> None:
    _, decision = run("ZZ99Z999")
    assert decision.decision in (Decision.NO_MATCH, Decision.INVALID_FORMAT)
    assert not decision.marks_attendance


def test_wrong_length_is_flagged() -> None:
    _, decision = run("DA26M04")
    assert decision.decision == Decision.INVALID_FORMAT
    assert not decision.marks_attendance


def test_genuine_ambiguity_asks_instead_of_guessing() -> None:
    """A 50/50 last character must prompt, not pick."""
    lattice = Lattice()
    lattice.extend_string("DA26M00")
    lattice.append({"4": 0.5, "5": 0.5})
    result = match(lattice, ROSTER)
    decision = decide(result, thresholds=THRESHOLDS)

    assert decision.decision == Decision.AMBIGUOUS
    assert decision.requires_user
    assert not decision.marks_attendance
    assert {c.roll_number for c in result.candidates[:2]} == {"DA26M004", "DA26M005"}


def test_ambiguity_is_distinguished_from_noise() -> None:
    """Both are low confidence; only one of them should prompt the user."""
    lattice = Lattice()
    lattice.extend_string("DA26M00")
    lattice.append({"4": 0.5, "5": 0.5})
    ambiguous = match(lattice, ROSTER)

    noise, _ = run("mumble mumble something")
    assert ambiguous.evidence > noise.evidence


def test_already_present_is_reported_not_double_marked() -> None:
    _, decision = run("DA26M004", present={"DA26M004"})
    assert decision.decision == Decision.ALREADY_PRESENT
    assert not decision.marks_attendance


def test_auto_confirm_can_be_disabled() -> None:
    lattice = RosterProfile.from_roster(ROSTER).constrain(normalize("DA26M004"))
    result = match(lattice, ROSTER)
    thresholds = DecisionThresholds(auto_confirm_enabled=False)
    decision = decide(result, thresholds=thresholds)
    assert decision.decision == Decision.NEEDS_CONFIRMATION
    assert decision.requires_user


def test_threshold_validation_rejects_impossible_policy() -> None:
    with pytest.raises(ValueError):
        DecisionThresholds(auto_confirm=0.5, confirm_floor=0.9).validate()


# ------------------------------------------------------ positional profile --
def test_profile_learns_the_roster_shape() -> None:
    assert PROFILE.pattern == "LLDDLDDD"
    group = PROFILE.by_length[8]
    assert group.position_class[5] == "D"
    assert group.position_class[0] == "L"
    assert PROFILE.lengths == {8}


def test_mixed_length_roster_matches_both_formats() -> None:
    """A 7-character roll must not be crowded out by 8-character neighbours."""
    roster = ROSTER + ["IC45387", "IC45388", "IC45389"]
    profile = RosterProfile.from_roster(roster)
    lengths = profile.lengths
    assert lengths == {7, 8}

    for text, expected in [
        ("IC45387", "IC45387"),
        ("eye see four five three eight seven", "IC45387"),
        ("DA26M004", "DA26M004"),
    ]:
        lattice = profile.constrain(normalize(text, roll_lengths=lengths))
        result = match(lattice, roster, roll_lengths=lengths)
        decision = decide(result, thresholds=THRESHOLDS, roll_lengths=lengths)
        assert decision.candidate is not None, text
        assert decision.candidate.roll_number == expected, text
        assert decision.marks_attendance, f"{text} -> {decision.decision}"


def test_length_the_roster_never_uses_is_invalid_format() -> None:
    roster = ROSTER + ["IC45387"]
    lengths = {7, 8}
    lattice = normalize("DA26M0041", roll_lengths=lengths)
    result = match(lattice, roster, roll_lengths=lengths)
    decision = decide(result, thresholds=THRESHOLDS, roll_lengths=lengths)
    assert decision.decision == Decision.INVALID_FORMAT
    assert "7 or 8" in decision.reason
    assert not decision.marks_attendance


def test_profile_resolves_oh_to_zero_at_a_digit_position() -> None:
    """The positional prior settles O/0 before the roster search even runs."""
    raw = normalize("D A two six M oh one two")
    assert set(raw.positions[5]) == {"0", "O"}

    constrained = PROFILE.constrain(normalize("D A two six M oh one two"))
    assert constrained.positions[5].get("0", 0) > 0.9
    assert constrained.best_path == "DA26M012"


def test_profile_is_permissive_on_a_tiny_roster() -> None:
    """Three students are not enough evidence to forbid characters."""
    tiny = RosterProfile.from_roster(["AA11A111", "AA11A112", "AA11A113"])
    lattice = tiny.constrain(normalize("AA11A999"))
    assert lattice.best_path == "AA11A999"


def test_normalisation_prefers_a_length_the_roster_uses() -> None:
    """The 'ee' length ambiguity resolves differently for different rosters."""
    # An 8-character roster wants EE25S083 (two letters from "ee").
    assert normalize("ee two five S zero eight three", roll_lengths={8}).best_path == (
        "EE25S083"
    )
    # A 7-character roster wants E25S083 (one letter).
    assert normalize("ee two five S zero eight three", roll_lengths={7}).best_path == (
        "E25S083"
    )


# ----------------------------------------------------- confusion learning --
def test_confusion_model_learns_from_corrections() -> None:
    model = ConfusionModel()
    before = model.score("0", "Q")
    for _ in range(30):
        model.observe("0", "Q")
    after = model.score("0", "Q")
    assert after > before
    assert after <= 0.75  # capped, so one habit cannot dominate


def test_a_single_correction_barely_moves_the_prior() -> None:
    model = ConfusionModel()
    before = model.score("0", "Q")
    model.observe("0", "Q")
    assert model.score("0", "Q") - before < 0.1


def test_correction_alignment_requires_equal_length() -> None:
    model = ConfusionModel()
    model.observe_correction("DA26M01", "DA26M012")
    assert not model.counts


def test_seed_confusions_are_symmetric() -> None:
    assert seed_score("O", "0") == seed_score("0", "O")
    assert seed_score("A", "A") == 1.0
    assert seed_score("Q", "7") < 0.05


# ------------------------------------------------------------- distance ----
def test_weighted_distance_prefers_plausible_confusions() -> None:
    model = ConfusionModel()
    # O->0 is a common slip; Q->0 is not, so the former should score higher.
    assert similarity("DA26M0O4", "DA26M004", model) > similarity(
        "DA26M0Q4", "DA26M004", model
    )


def test_plain_levenshtein() -> None:
    assert plain_levenshtein("DA26M004", "DA26M004") == 0
    assert plain_levenshtein("DA26M004", "DA26M005") == 1
    assert plain_levenshtein("", "ABC") == 3
