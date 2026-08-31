"""ASR engine interface.

Every backend -- MLX, faster-whisper, or the deterministic mock used by the
test suite -- implements this same small protocol.  Keeping the surface this
narrow is what lets the whole pipeline be tested end to end without a
microphone, and lets the default engine be chosen by benchmark rather than by
assertion.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np


@dataclass
class Transcription:
    """One ASR result."""

    text: str
    #: Normalised acoustic confidence on ``[0, 1]``.  Derived from the model's
    #: average token log-probability where available; 1.0 when the backend
    #: exposes nothing useful.
    confidence: float = 1.0
    language: str = "en"
    duration_ms: int = 0
    latency_ms: int = 0
    engine: str = ""
    model: str = ""
    raw: Dict = field(default_factory=dict)

    def to_json(self) -> Dict:
        return {
            "text": self.text,
            "confidence": round(self.confidence, 4),
            "duration_ms": self.duration_ms,
            "latency_ms": self.latency_ms,
            "engine": self.engine,
            "model": self.model,
        }


@dataclass
class ModelOption:
    """A model the user may choose, with the trade-offs spelled out."""

    size: str
    label: str
    approx_download_mb: int
    approx_ram_mb: int
    speed: str
    accuracy: str
    recommended: bool = False


#: Presented in the settings UI so the user is never asked to pick blind.
MODEL_OPTIONS: List[ModelOption] = [
    ModelOption("tiny", "Tiny", 75, 390, "Fastest", "Lowest", False),
    ModelOption("base", "Base", 145, 500, "Very fast", "Low", False),
    ModelOption(
        "small", "Small", 484, 1000, "Fast", "Good", True
    ),
    ModelOption("medium", "Medium", 1500, 2600, "Moderate", "Very good", False),
    ModelOption("large", "Large v3 turbo", 1600, 3000, "Moderate", "Best", False),
]


class ASREngine(ABC):
    """Base class for speech recognition backends."""

    name: str = "base"

    def __init__(self, model_size: str = "small", language: str = "en") -> None:
        self.model_size = model_size
        self.language = language
        self._loaded = False

    @property
    def loaded(self) -> bool:
        return self._loaded

    @property
    def model_id(self) -> str:
        return self.model_size

    @abstractmethod
    def load(self) -> None:
        """Load the model.  Called once, off the request path where possible."""

    @abstractmethod
    def transcribe(
        self,
        audio: np.ndarray,
        *,
        sample_rate: int = 16000,
        prompt: Optional[str] = None,
        beam_size: int = 5,
        temperature: float = 0.0,
    ) -> Transcription:
        """Transcribe mono float32 audio in ``[-1, 1]``."""

    def unload(self) -> None:
        self._loaded = False

    def warmup(self, sample_rate: int = 16000) -> None:
        """Run one throwaway inference so the first real utterance is not slow.

        Whisper implementations do a substantial amount of lazy work on the
        first call (kernel compilation, weight paging).  Paying that cost at
        start-up rather than mid-sentence is worth the second it takes.
        """
        if not self._loaded:
            self.load()
        silence = np.zeros(sample_rate // 2, dtype=np.float32)
        try:
            self.transcribe(silence, sample_rate=sample_rate)
        except Exception:  # pragma: no cover - warmup must never be fatal
            pass

    def info(self) -> Dict:
        return {
            "engine": self.name,
            "model": self.model_id,
            "loaded": self._loaded,
            "language": self.language,
        }


def logprob_to_confidence(avg_logprob: Optional[float]) -> float:
    """Map Whisper's average token log-probability onto ``[0, 1]``.

    Whisper's ``avg_logprob`` is not a calibrated probability, and on very
    short utterances it skews pessimistic.  This mapping is intentionally
    gentle -- the matcher weights acoustic confidence lightly precisely
    because this number cannot bear much weight.
    """
    if avg_logprob is None:
        return 1.0
    # avg_logprob typically falls in [-1.5, 0]; map that onto [0.3, 1.0].
    scaled = 1.0 + (avg_logprob / 1.5)
    return max(0.0, min(1.0, 0.3 + 0.7 * max(0.0, scaled)))


def rms_dbfs(audio: np.ndarray) -> float:
    """Root-mean-square level of a float32 buffer, in dBFS."""
    if audio.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))
    if rms <= 1e-9:
        return -120.0
    return 20.0 * math.log10(rms)
