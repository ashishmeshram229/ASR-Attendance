"""End-to-end: speech -> recognition -> match -> mark -> export.

Uses :class:`~app.asr.engines.MockEngine`, which replays scripted transcripts
through the *real* pipeline.  Everything downstream of the acoustic model is
exercised exactly as it is in production, so these tests catch integration
breaks that unit tests on the individual layers would not.
"""

from __future__ import annotations

import csv
import io

import numpy as np
import pytest

from app.api.deps import AppContext
from app.asr.engines import MockEngine
from app.asr.prompt import build_prompt, roster_prefixes
from app.asr.vad import VadConfig, VoiceActivityDetector, pcm16_to_float32
from app.core.models import AttendanceStatus
from app.matching.decision import Decision
from app.services import export_service


# ---------------------------------------------------------- the happy path --
def test_full_attendance_run(ctx: AppContext, session: int, roster: int) -> None:
    """A realistic sequence of spoken utterances, marked and exported."""
    spoken = [
        ("DA26M001", "DA26M001"),                       # clean
        ("D A two six M zero zero two", "DA26M002"),    # character mode
        ("delta alpha two six mike oh oh three", "DA26M003"),  # NATO + "oh"
        ("DA26MO04", "DA26M004"),                       # O/0 slip
        ("EE twenty five S zero zero five", "EE25S005"),# number phrase
    ]

    engine = MockEngine(script=[t for t, _ in spoken])
    ctx.engines.set_engine(engine)

    for transcript, expected in spoken:
        result = ctx.recognition_service.recognize(
            transcript, session_id=session, group_id=roster
        )
        assert result.candidate is not None, transcript
        assert result.candidate.roll_number == expected, transcript
        assert result.marked is True, f"{transcript} -> {result.decision}"

    summary = ctx.session_service.summary(session)
    assert summary.present == 5
    assert summary.total == len(ctx.roster_service.rolls(roster))

    marked = {
        r.roll_number for r in summary.rows if r.status == AttendanceStatus.PRESENT
    }
    assert marked == {e for _, e in spoken}


def test_export_csv_round_trips(ctx: AppContext, session: int, roster: int) -> None:
    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M001")
    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M002")

    summary = ctx.session_service.summary(session)
    payload = export_service.to_csv(summary)
    rows = list(csv.DictReader(io.StringIO(payload.decode())))

    assert len(rows) == summary.total
    present = [r for r in rows if r["status"] == "Present"]
    assert {r["roll_number"] for r in present} == {"DA26M001", "DA26M002"}
    assert all(r["timestamp"] for r in present)
    absent = [r for r in rows if r["status"] == "Absent"]
    assert all(r["timestamp"] == "" for r in absent)


def test_export_xlsx_is_a_real_workbook(ctx: AppContext, session: int) -> None:
    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M001")
    summary = ctx.session_service.summary(session)
    payload, media_type = export_service.to_xlsx(summary)

    if media_type == "text/csv":
        pytest.skip("openpyxl not installed; export fell back to CSV as designed")

    assert payload[:2] == b"PK"
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(payload))
    assert "Attendance" in wb.sheetnames
    assert "Session Info" in wb.sheetnames


# ------------------------------------------------------------ safety path --
def test_uncertain_utterance_is_not_marked_then_user_corrects(
    ctx: AppContext, session: int, roster: int
) -> None:
    """The core safety loop: refuse to guess, let the human decide, learn."""
    result = ctx.recognition_service.recognize(
        "DA26MQ04", session_id=session, group_id=roster
    )
    assert result.marked is False
    assert result.decision != Decision.AUTO_CONFIRMED.value
    assert ctx.attendance_repo.present_set(session) == set()

    ctx.recognition_service.confirm(
        session_id=session,
        roll_number="DA26M004",
        raw_transcript="DA26MQ04",
        normalized=result.normalized,
        confidence=result.confidence,
        corrected_from=result.candidate.roll_number if result.candidate else None,
    )
    assert ctx.attendance_repo.present_set(session) == {"DA26M004"}
    assert len(ctx.personalization_repo.corrections()) == 1


def test_noise_between_roll_numbers_marks_nobody(
    ctx: AppContext, session: int, roster: int
) -> None:
    for noise in ("okay everyone", "next please", "um", "right then"):
        result = ctx.recognition_service.recognize(
            noise, session_id=session, group_id=roster
        )
        assert result.marked is False, noise
    assert ctx.attendance_repo.present_set(session) == set()


def test_cancel_word_aborts(ctx: AppContext, session: int, roster: int) -> None:
    result = ctx.recognition_service.recognize(
        "DA26M001 cancel", session_id=session, group_id=roster
    )
    assert result.marked is False
    assert ctx.attendance_repo.present_set(session) == set()


def test_repeated_utterance_reports_already_present(
    ctx: AppContext, session: int, roster: int
) -> None:
    first = ctx.recognition_service.recognize(
        "DA26M001", session_id=session, group_id=roster
    )
    assert first.marked is True

    second = ctx.recognition_service.recognize(
        "DA26M001", session_id=session, group_id=roster
    )
    assert second.marked is False
    assert second.already_present is True
    assert ctx.session_service.summary(session).present == 1


def test_manual_entry_works_without_any_asr(
    ctx: AppContext, session: int, roster: int
) -> None:
    """Section 16: the app must stay usable when speech fails entirely."""
    ctx.engines.set_engine(MockEngine(script=[""]))
    result = ctx.recognition_service.recognize(
        "", session_id=session, group_id=roster
    )
    assert result.marked is False

    ctx.recognition_service.confirm(session_id=session, roll_number="DA26M007")
    assert ctx.attendance_repo.present_set(session) == {"DA26M007"}


# ------------------------------------------------------- decoder biasing ---
def test_roster_prompt_contains_real_prefixes(ctx: AppContext, roster: int) -> None:
    rolls = ctx.roster_service.rolls(roster)
    prompt = build_prompt(rolls)
    assert prompt is not None
    assert "DA26M" in prompt
    assert len(prompt) <= 700

    prefixes = roster_prefixes(rolls)
    assert "EE25S" in prefixes


def test_prompt_is_none_for_an_empty_roster() -> None:
    assert build_prompt([]) is None


# ----------------------------------------------------------------- VAD -----
def _tone(ms: int, sample_rate: int = 16000, amplitude: float = 0.3) -> np.ndarray:
    n = int(sample_rate * ms / 1000)
    t = np.arange(n) / sample_rate
    # Speech-like: a low fundamental so the zero-crossing check passes.
    return (amplitude * np.sin(2 * np.pi * 160 * t)).astype(np.float32)


def _silence(ms: int, sample_rate: int = 16000) -> np.ndarray:
    return np.zeros(int(sample_rate * ms / 1000), dtype=np.float32)


def test_vad_emits_one_utterance_after_trailing_silence() -> None:
    vad = VoiceActivityDetector(
        VadConfig(silence_timeout_ms=300, min_utterance_ms=200, partial_results=False)
    )
    events = []
    events += vad.push(_silence(400))
    events += vad.push(_tone(700))
    events += vad.push(_silence(600))

    utterances = [e for e in events if e.kind == "utterance"]
    assert len(utterances) == 1
    assert utterances[0].duration_ms >= 700


def test_vad_does_not_split_on_gaps_between_spoken_characters() -> None:
    """"D A ... two five ... M" must stay one utterance."""
    vad = VoiceActivityDetector(
        VadConfig(silence_timeout_ms=600, min_utterance_ms=200, partial_results=False)
    )
    events = []
    events += vad.push(_silence(400))
    for _ in range(4):
        events += vad.push(_tone(250))
        events += vad.push(_silence(180))  # shorter than the timeout
    events += vad.push(_silence(800))

    utterances = [e for e in events if e.kind == "utterance"]
    assert len(utterances) == 1


def test_vad_ignores_a_short_click() -> None:
    vad = VoiceActivityDetector(
        VadConfig(silence_timeout_ms=300, min_utterance_ms=400, partial_results=False)
    )
    events = []
    events += vad.push(_silence(400))
    events += vad.push(_tone(80))
    events += vad.push(_silence(600))
    assert not [e for e in events if e.kind == "utterance"]


def test_vad_caps_a_runaway_utterance() -> None:
    vad = VoiceActivityDetector(
        VadConfig(max_utterance_ms=1000, min_utterance_ms=200, partial_results=False)
    )
    events = vad.push(_silence(300)) + vad.push(_tone(4000))
    utterances = [e for e in events if e.kind == "utterance"]
    assert utterances
    assert utterances[0].duration_ms <= 1200


def test_pcm_conversion_round_trips() -> None:
    from app.asr.vad import float32_to_pcm16

    original = np.array([0.0, 0.5, -0.5, 0.999], dtype=np.float32)
    restored = pcm16_to_float32(float32_to_pcm16(original))
    assert np.allclose(original, restored, atol=1e-3)


def test_pcm_conversion_handles_empty() -> None:
    assert pcm16_to_float32(b"").size == 0
