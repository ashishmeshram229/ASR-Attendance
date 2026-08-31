"""Voice calibration and the base-vs-personalised evaluation.

Calibration is *not* model fine-tuning.  The user reads a prompt set (A-Z,
0-9, and some complete roll numbers); each recording is transcribed by the same
engine used in production, and the difference between what they said and what
came back is recorded as labelled confusion evidence.

That evidence feeds the same :class:`~app.matching.confusion.ConfusionModel`
the live pipeline uses, so personalisation costs one forward pass per prompt
rather than a training run -- which is the only thing that makes sense on a
laptop, and which section 11 asks for explicitly.

Whether it actually helps is a question, not a claim: :func:`evaluate` measures
base against personalised on held-out samples and reports the difference,
including when the difference is negative.
"""

from __future__ import annotations

import logging
import uuid
import wave
from pathlib import Path
from typing import List, Optional

import numpy as np
from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from app.api.deps import get_context
from app.core.models import CalibrationPrompt, EvaluationMetrics
from app.matching.confusion import ConfusionModel
from app.matching.matcher import match
from app.matching.normalize import normalize, normalize_manual
from app.personalization.evaluate import evaluate_transcripts

log = logging.getLogger(__name__)
calibration_router = APIRouter(prefix="/api/calibration")

LETTERS = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
DIGITS = list("0123456789")


@calibration_router.get("/prompts", response_model=List[CalibrationPrompt])
def prompts(
    repeats: int = 1, include_rolls: int = 8, group_id: Optional[int] = None
) -> List[CalibrationPrompt]:
    """The script the user reads aloud.

    Letters and digits are grouped into short lines rather than presented one
    at a time: reading "A B C D E" in one breath is both faster and closer to
    how roll numbers are actually spoken than reading "A" twenty-six times.
    """
    ctx = get_context()
    items: List[CalibrationPrompt] = []

    for _ in range(max(1, repeats)):
        for i in range(0, len(LETTERS), 5):
            items.append(
                CalibrationPrompt(
                    kind="letter", text=" ".join(LETTERS[i : i + 5]), index=0, total=0
                )
            )
        for i in range(0, len(DIGITS), 5):
            items.append(
                CalibrationPrompt(
                    kind="digit", text=" ".join(DIGITS[i : i + 5]), index=0, total=0
                )
            )

    if include_rolls and group_id is not None:
        rolls = ctx.roster_service.rolls(group_id)
        if rolls:
            step = max(1, len(rolls) // include_rolls)
            for roll in rolls[::step][:include_rolls]:
                items.append(
                    CalibrationPrompt(kind="roll", text=roll, index=0, total=0)
                )

    for idx, item in enumerate(items):
        item.index = idx
        item.total = len(items)
    return items


@calibration_router.post("/sample")
async def submit_sample(
    prompt_text: str = Form(...),
    prompt_kind: str = Form("letter"),
    audio: UploadFile = File(...),
) -> dict:
    """Transcribe one calibration recording and record what was heard."""
    ctx = get_context()
    raw = await audio.read()
    samples = _decode_pcm(raw)
    if samples.size == 0:
        raise HTTPException(status_code=400, detail="Empty recording")

    if not ctx.engines.ensure_loaded():
        raise HTTPException(
            status_code=503,
            detail=f"ASR unavailable: {ctx.engines.load_error}",
        )

    engine = ctx.engines.get()
    with ctx.engines.lock:
        transcription = engine.transcribe(
            samples, sample_rate=ctx.settings.sample_rate
        )

    lattice = normalize(transcription.text)
    heard = lattice.best_path
    expected = normalize_manual(prompt_text)

    audio_path = None
    if ctx.settings.store_calibration_audio:
        audio_path = _write_wav(samples, ctx.settings.calibration_dir, ctx.settings.sample_rate)

    ctx.personalization_repo.add_calibration_sample(
        prompt_text=prompt_text,
        prompt_kind=prompt_kind,
        transcript=transcription.text,
        normalized=heard,
        audio_path=audio_path,
        duration_ms=transcription.duration_ms,
        asr_engine=transcription.engine,
        asr_model=transcription.model,
    )

    # Same length means the alignment is trustworthy, so this is usable
    # supervision for the confusion model.
    learned = 0
    if len(heard) == len(expected) and heard != expected:
        for h, t in zip(heard, expected):
            if h != t:
                ctx.personalization_repo.bump_confusion(
                    t, h, ctx.settings.correction_weight
                )
                learned += 1

    return {
        "transcript": transcription.text,
        "normalized": heard,
        "expected": expected,
        "correct": heard == expected,
        "aligned": len(heard) == len(expected),
        "confusions_learned": learned,
        "latency_ms": transcription.latency_ms,
    }


@calibration_router.get("/samples")
def samples(limit: int = 500) -> List[dict]:
    return get_context().personalization_repo.calibration_samples(limit)


@calibration_router.delete("/samples")
def clear_samples() -> dict:
    """Delete calibration data *and* the audio files it refers to."""
    ctx = get_context()
    paths = ctx.personalization_repo.clear_calibration()
    removed = 0
    for path in paths:
        try:
            Path(path).unlink(missing_ok=True)
            removed += 1
        except OSError:  # pragma: no cover - filesystem-specific
            log.warning("Could not delete calibration audio %s", path)
    return {"ok": True, "audio_files_removed": removed}


@calibration_router.post("/evaluate", response_model=List[EvaluationMetrics])
def evaluate(group_id: int, holdout: float = 0.5) -> List[EvaluationMetrics]:
    """Measure base vs personalised on recorded calibration samples.

    Splits the samples so the personalised model is never evaluated on the
    corrections it learned from -- otherwise the comparison is meaningless and
    personalisation would appear to help even when it does not.
    """
    ctx = get_context()
    rows = ctx.personalization_repo.calibration_samples(limit=5000)
    usable = [
        r for r in rows
        if r.get("prompt_kind") == "roll" and r.get("transcript")
    ]
    if len(usable) < 4:
        raise HTTPException(
            status_code=400,
            detail=(
                "Need at least 4 recorded roll-number samples to compare "
                "base and personalised decoding"
            ),
        )

    split = max(1, int(len(usable) * (1 - holdout)))
    train, test = usable[:split], usable[split:]
    if not test:
        train, test = usable[:-2], usable[-2:]

    students = ctx.roster_service.students(group_id)
    profile = ctx.roster_service.profile(group_id)

    base_model = ConfusionModel()
    personalized = ConfusionModel()
    for row in train:
        personalized.observe_correction(
            row.get("normalized") or "", normalize_manual(row["prompt_text"])
        )

    cases = [
        (row["transcript"], normalize_manual(row["prompt_text"]))
        for row in test
    ]

    return [
        evaluate_transcripts(
            cases, students, profile, base_model, ctx.settings, label="Base ASR"
        ),
        evaluate_transcripts(
            cases, students, profile, personalized, ctx.settings,
            label="Personalised decoder",
        ),
    ]


def _decode_pcm(raw: bytes) -> np.ndarray:
    """Accept either a WAV file or bare 16-bit PCM."""
    if raw[:4] == b"RIFF":
        import io

        with wave.open(io.BytesIO(raw), "rb") as wav:
            frames = wav.readframes(wav.getnframes())
            width = wav.getsampwidth()
        if width != 2:
            return np.zeros(0, dtype=np.float32)
        return np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if len(raw) < 2:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def _write_wav(samples: np.ndarray, directory: Path, sample_rate: int) -> str:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"cal_{uuid.uuid4().hex[:12]}.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return str(path)
